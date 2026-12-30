import datetime

from bisect import insort
from datetime import timedelta
from time import monotonic
from typing import List, Dict, Tuple

import numpy as np
from scipy.optimize import linear_sum_assignment

from events.EventNames import EventNames
from events.event_bus import default_bus
from reasoning.agents.prompts.asa_rejects import CAPACITY_ERROR_THRESHOLD
from reasoning.agents.tools.distance_calculator import distance_calculator
from reasoning.environment.IncidentStore import IncidentStore
from reasoning.models.agent_exposed_data import AgentExposedData
from reasoning.models.bus import Bus
from reasoning.models.network_graph import StopNode
from reasoning.models.timetabling import Trip


NOT_ALLOWED = 1e9  # Cost of a forbidden pairing, or penalty for unallocated trip.
DRIVE_WEIGHT = 0.001  # Only decides between buses which would be equally late
CAPACITY_WEIGHT = 0.000001  # Only breaks ties in lateness and drive time
ON_TIME_SECONDS = 60  # A bus this close to on time counts as on time in the warm-up
RETURN_STOP_SECONDS = 300  # Furthest a return trip can start from where the bus arrives
AGENT_NAME = "ZAHEDI"  # Name shown in the system status and used for profiling events
START_UP_GRACE = 2 # Hours of grace period at the start of the day, during which buses are allocated by capacity fit alone. This is to prevent starvation of buses at the start of the day.

def at_hub(stop: StopNode, hub_name: str) -> bool:
    return stop.name.startswith(hub_name)


def uses_hub(trip: Trip, hub_name: str) -> bool:
    return at_hub(trip.calling_points[0].stop, hub_name) or at_hub(trip.calling_points[-1].stop, hub_name)


class AdaptedZahediAllocator:
    """
    This class is an adaptation of what was defined in Zahedi et al. (2023)
    for the purposes of profiling and testing ADBAS.

    Zahedis system is defined by its hub and spoke allocation strategy,
    in which the goal of the allocator is to allocate buses to trips with the lowest
    total cost and penalties.
    Cost is accrued through how late a trip would leave with that bus from the hub;
    penalties are the cost of a trip being left unallocated.

    Traditionally, this is solved at dispatch time. However, to keep its constraints fair
    with that of ADBAS, we will be allocating it ahead of time, based off the prediction of where the bus
    will be at dispatch time. How far ahead is set by lookahead, in minutes: 10 for 'zahedi', or 90 for
    'zahedi-90-lookahead', the same as the simulator asks of ADBAS. The first two hours of buses will be allocated to trips by capacity-fit alone
    (among the buses which can get there on time),
    to prevent the allocator from being starved of buses at the beginning of the day.

    However, unlike Zahedi et al., ADBAS does not rely on a hub and spoke model, and also assumes each
    route has varying passenger demand with a diverse bus fleet.
    Therefore, an adpotation of Zahedi's allocator is needed to allow for a fair comparison.
    In specific:
        - If a bus does not originate from the hub, it will be allocated the nearest bus at the time which can legally and ethically complete the route.
        - Support deadrunning buses, which Zahedi's allocator does not support outside of bay movements.
        - Support for a diverse bus fleet, through the filtering of illegal or innapropriate buses due to insufficient capacity. Use capacity-best fit as a tiebreaker.
        - If no buses are perfectly suitable, then allow for innapropriate capacity buses. If still impossible, cancel the route outright.

    Limitation: unlike Zahedi et al., hub departures are solved using only the trips which are due for
    allocation (after the first two hours, those leaving within the lookahead which have not yet been
    allocated). It does not look beyond them, so it never holds a bus back for a later trip. A longer
    lookahead commits buses earlier, rather than re-solving trips which already have one.
    """

    def __init__(self, data: AgentExposedData, hub_name: str, lookahead: float):
        self._data = data
        self._hub_name = hub_name  # environment.hub_name in config.yaml

        # For warm-up period. Trips with no calling points report a 1970 start, so skip them.
        self._earliest_trip_start : datetime.datetime = min(
            (t.start_time(True) for t in data.environment().trips.values() if t.calling_points),
            default=None)
        if self._earliest_trip_start is None: raise ValueError("No trips in environment")

        # Bus ID : IDs of the trips this allocator has given it, in start time order. Unlike the bus's
        # queue, trips stay here once they finish.
        self._assigned_trips: Dict[int, List[int]] = {}
        self._cancelled_trip_ids: set[int] = set()
        self._pending_trips = 0  # Shown in the system status
        self._lookahead = lookahead

    def _get_trips_in_time_window(self, time_threshold: timedelta) -> List[Trip]:
        """
        Returns a list of trips that are due to be allocated within the time threshold.
        """
        environment = self._data.environment()
        now = environment.current_time
        latest_start = now + time_threshold
        return [t for t in environment.trips.values()
                if t.calling_points and t.start_time(True) <= latest_start and t.end_time(True) >= now
                and t.id not in self._cancelled_trip_ids]

    def allocate_relevant_trips(self, time_threshold: timedelta) -> None:
        # Get the current simulation time
        time = self._data.environment().current_time

        # The time threshold is the time window before the allocations in which ADBAS would want.
        # Zahedi's allocator is designed to allocate buses at dispatch time, but ADBAS is asked to allocate 90 minutes ahead.
        # So time_threshold is ignored in favour of this allocator's own lookahead, UNLESS its the first few trips of the day.
        if time - self._earliest_trip_start < timedelta(hours=START_UP_GRACE):
            trips_required = self._get_trips_in_time_window(timedelta(hours=START_UP_GRACE))
        else:
            trips_required = self._get_trips_in_time_window(timedelta(minutes=self._lookahead))

        self.allocate_buses([t.id for t in trips_required])

    def __filter_buses_incompatible_with_trip(self, trip : Trip) -> List[Bus]:
        """
        Filters out buses that are incompatible with the trip, due to:
            - Faults (withdrawn)
            - Queued trips that overlap this one
            - Later queued trips which it could not deadrun to in time after this one
        A bus which would only be late for this trip is kept, since lateness is a cost.
            - Would cause a danger to passengers (low bridges; not implemented in ADBAS yet)
        """
        environment = self._data.environment()
        start, end = trip.start_time(True), trip.end_time(True)
        last_stop = trip.calling_points[-1].stop

        def drive(a: StopNode, b: StopNode) -> timedelta:
            return timedelta(seconds=float(distance_calculator(a, b)))

        filtered_buses = []
        for bus in environment.buses.values():
            if bus.faults:
                continue

            for queued_id in bus.current_trip_id_queue or []:
                queued = environment.trips[queued_id]
                if queued.start_time(True) <= start:
                    if queued.end_time(True) > start:  # Still running when this trip is due to leave
                        break
                # Runs after this trip: we must finish and deadrun to it in time
                elif end + drive(last_stop, queued.calling_points[0].stop) > queued.start_time(True):
                    break
            else:  # No queued trip clashes
                filtered_buses.append(bus)

        return filtered_buses

    def __prefer_big_enough(self, buses: List[Bus], legs: List[Trip | None]) -> List[Bus]:
        """
        Of the buses which can do the legs, those big enough for the busiest one. If none are, all of them.
        """
        loading = max(trip.average_passenger_loading() for trip in legs if trip is not None)
        big_enough = [b for b in buses if b.capacity >= loading * CAPACITY_ERROR_THRESHOLD]
        return big_enough or buses

    def __assign_bus_to_trip(self, bus: Bus, trip: Trip) -> None:
        """
        Queues the trip on the bus and records the assignment. Both lists are kept in start time order.
        """
        trips = self._data.environment().trips
        if bus.current_trip_id_queue is None:
            bus.current_trip_id_queue = []

        for trip_ids in (bus.current_trip_id_queue, self._assigned_trips.setdefault(bus.id, [])):
            insort(trip_ids, trip.id, key=lambda i: trips[i].start_time(True))

    def __cancel_trip(self, trip: Trip) -> None:
        """
        Cancels the trip: takes it off any bus and tells the simulator.
        """
        if trip.id in self._cancelled_trip_ids:
            return  # Only announce a cancellation once
        self._cancelled_trip_ids.add(trip.id)

        for bus in self._data.environment().buses.values():
            if bus.current_trip_id_queue and trip.id in bus.current_trip_id_queue:
                bus.current_trip_id_queue.remove(trip.id)
        for trip_ids in self._assigned_trips.values():
            if trip.id in trip_ids:
                trip_ids.remove(trip.id)

        default_bus.emit(EventNames.TRIP_CANCELLED, trip_id=trip.id)
        default_bus.emit(EventNames.ENVIRONMENT_CHANGED)

    def __split_hubbable_and_non_hubbable_buses(self, buses: List[Bus]) -> Tuple[List[Bus], List[Bus]]:
        environment = self._data.environment()
        hub_buses, non_hub_buses = [], []
        for bus in buses:
            # The trip the bus is on or heading to, otherwise the last one we gave it
            trip_ids = bus.current_trip_id_queue[:1] if bus.current_trip_id_queue \
                else self._assigned_trips.get(bus.id, [])[-1:]

            if trip_ids:
                is_hub_bus = uses_hub(environment.trips[trip_ids[0]], self._hub_name)
            else:  # Never assigned, so go by where it is
                is_hub_bus = (bus.current_stop_id is not None
                              and at_hub(environment.stops[bus.current_stop_id], self._hub_name))

            (hub_buses if is_hub_bus else non_hub_buses).append(bus)
        return hub_buses, non_hub_buses

    def __price_bus(self, bus: Bus, trip: Trip) -> float:
        """
        Returns the cost of assigning this bus to this trip. Lower is better.
        """
        environment = self._data.environment()
        start = trip.start_time(True)
        free_at = environment.current_time
        stop = environment.stops.get(bus.current_stop_id)

        # Work through the trips queued before this one, carrying any lateness from each to the next
        delay = timedelta(seconds=bus.delay_seconds)
        for position, queued_id in enumerate(bus.current_trip_id_queue or []):
            queued = environment.trips[queued_id]
            if queued.start_time(True) > start:
                break
            if position == 0 and queued.start_time(True) + delay <= environment.current_time:
                free_at = max(free_at, queued.end_time(True) + delay)  # Already under way
            else:
                to_first_stop = float(distance_calculator(stop, queued.calling_points[0].stop)) if stop else 0.0
                # The simulator's delay only covers the trip at the front of the queue
                due_out = queued.start_time(True) + (delay if position == 0 else timedelta(0))
                sets_off = max(due_out, free_at + timedelta(seconds=to_first_stop))
                free_at = sets_off + (queued.end_time(True) - queued.start_time(True))
            stop = queued.calling_points[-1].stop

        drive = float(distance_calculator(stop, trip.calling_points[0].stop)) if stop else 0.0
        lateness = max(0.0, (free_at - start).total_seconds() + drive)
        capacity_fit = abs(bus.capacity - trip.average_passenger_loading())

        return lateness + DRIVE_WEIGHT * drive + CAPACITY_WEIGHT * capacity_fit

    def __find_return_trip(self, trip: Trip, taken: set) -> Trip | None:
        """
        For a trip from the hub to a spoke, the next trip on the same service back to the hub.
        """
        first_stop, last_stop = trip.calling_points[0].stop, trip.calling_points[-1].stop
        if not at_hub(first_stop, self._hub_name) or at_hub(last_stop, self._hub_name):
            return None

        returns = (t for t in self._data.environment().trips.values()
                   if t.calling_points and t.id not in taken and t.service.id == trip.service.id
                   and t.start_time(True) >= trip.end_time(True)
                   and at_hub(t.calling_points[-1].stop, self._hub_name)
                   # The other side of the road has a different stop ID, so go by drive time
                   and distance_calculator(last_stop, t.calling_points[0].stop) <= RETURN_STOP_SECONDS)
        return min(returns, key=lambda t: t.start_time(True), default=None)

    def __assign_legs(self, bus: Bus, legs: List[Trip | None], queued_ids: set) -> None:
        for trip in legs:
            if trip is None:
                continue
            interlined = bool(bus.current_trip_id_queue)
            self.__assign_bus_to_trip(bus, trip)
            queued_ids.add(trip.id)
            if interlined:
                default_bus.emit(EventNames.INTERLINED)
            default_bus.emit(EventNames.ENVIRONMENT_CHANGED)

    def __allocate_from_hub(self, trips: List[Trip], queued_ids: set) -> None:
        """
        Matches hub buses to trips leaving the hub, solving them all together. A bus is only matched
        to a trip if it can also take its return.
        """
        hub_buses, _ = self.__split_hubbable_and_non_hubbable_buses(list(self._data.environment().buses.values()))
        returns: List[Trip | None] = []
        costs = np.full((len(hub_buses), len(trips)), NOT_ALLOWED)

        for column, trip in enumerate(trips):
            claimed = {t.id for t in returns if t is not None}
            return_trip = self.__find_return_trip(trip, queued_ids | self._cancelled_trip_ids | claimed)
            returns.append(return_trip)

            able = {b.id for b in self.__filter_buses_incompatible_with_trip(trip)}
            if return_trip is not None:
                able &= {b.id for b in self.__filter_buses_incompatible_with_trip(return_trip)}

            # Preference is judged over every bus which can, so a trip no hub bus is big enough for
            # is left for the second pass to give to a bigger bus from elsewhere
            buses = [b for b in self._data.environment().buses.values() if b.id in able]
            preferred = {b.id for b in self.__prefer_big_enough(buses, [trip, return_trip])}

            for row, bus in enumerate(hub_buses):
                if bus.id in preferred:
                    costs[row, column] = self.__price_bus(bus, trip)

        for row, column in zip(*linear_sum_assignment(costs)):
            if costs[row, column] < NOT_ALLOWED:
                self.__assign_legs(hub_buses[row], [trips[column], returns[column]], queued_ids)

    def __allocate_single(self, trip: Trip, queued_ids: set, by_capacity_fit: bool) -> None:
        """
        Gives one trip, and its return if it has one, to a single bus. Cancels it if no bus can take it.
        """
        candidates = self.__filter_buses_incompatible_with_trip(trip)
        if not candidates:
            self.__cancel_trip(trip)
            return

        return_trip = self.__find_return_trip(trip, queued_ids | self._cancelled_trip_ids)
        if return_trip is not None:
            able = {b.id for b in self.__filter_buses_incompatible_with_trip(return_trip)}
            both = [b for b in candidates if b.id in able]
            if both:
                candidates = both
            else:  # No bus can do both, so still run the outward trip
                return_trip = None

        candidates = self.__prefer_big_enough(candidates, [trip, return_trip])

        if by_capacity_fit:  # Warm-up: the closest fit among the buses which can get there on time
            loading = max(t.average_passenger_loading() for t in (trip, return_trip) if t is not None)

            def warm_up_key(bus: Bus):
                price = self.__price_bus(bus, trip)
                late = price > ON_TIME_SECONDS
                return late, 0.0 if late else abs(bus.capacity - loading), price  # If late, least late wins

            best = min(candidates, key=warm_up_key)
        else:  # Lateness comes first in the price, then drive time: the nearest bus which is on time
            best = min(candidates, key=lambda b: self.__price_bus(b, trip))

        self.__assign_legs(best, [trip, return_trip], queued_ids)

    @staticmethod
    def __record_steps(started: float, trip_count: int) -> None:
        """
        Reports one step to the profiler per trip dealt with, sharing the time taken between them.
        """
        if not trip_count:
            return
        duration_ms = (monotonic() - started) * 1000 / trip_count
        for _ in range(trip_count):
            default_bus.emit(EventNames.STEP_COMPLETE, agent=AGENT_NAME, duration_ms=duration_ms)

    def allocate_buses(self, trip_ids: List[int]) -> None:
        """
        Allocates the given trips. Trips starting in the warm-up period go by capacity fit,
        among buses which can be on time. After that,
        hub departures are solved together (Zahedi et al., section 4.2), and whatever is left takes the
        nearest bus. A bus leaving the hub is also given its return trip.
        """
        environment = self._data.environment()
        queued_ids = {i for b in environment.buses.values() for i in (b.current_trip_id_queue or [])}
        # Skip trips already dealt with, so a trip is never cancelled while a bus is running it
        due = sorted((environment.trips[i] for i in trip_ids
                      if i not in queued_ids and i not in self._cancelled_trip_ids),
                     key=lambda t: t.start_time(True))
        if not due:
            return

        warm_up_end = self._earliest_trip_start + timedelta(hours=START_UP_GRACE)

        def dealt_with() -> int:
            return len(queued_ids) + len(self._cancelled_trip_ids)

        def one_at_a_time(trips: List[Trip], by_capacity_fit: bool) -> None:
            for trip in trips:
                if trip.id in queued_ids:  # Matched already, or reserved as a return
                    continue
                started, before = monotonic(), dealt_with()
                self.__allocate_single(trip, queued_ids, by_capacity_fit)
                self.__record_steps(started, dealt_with() - before)

        self._pending_trips = len(due)
        default_bus.emit(EventNames.AGENT_BUSY, agent=AGENT_NAME, queue_depth=self._pending_trips)
        try:
            one_at_a_time([t for t in due if t.start_time(True) < warm_up_end], by_capacity_fit=True)

            later = [t for t in due if t.start_time(True) >= warm_up_end and t.id not in queued_ids]
            started, before = monotonic(), dealt_with()
            self.__allocate_from_hub(
                [t for t in later if at_hub(t.calling_points[0].stop, self._hub_name)], queued_ids)
            self.__record_steps(started, dealt_with() - before)

            one_at_a_time(later, by_capacity_fit=False)
        finally:  # The simulator stays paused until the queue is reported empty
            self._pending_trips = 0
            default_bus.emit(EventNames.AGENT_BUSY, agent=AGENT_NAME, queue_depth=0)

    def send_log(self, msg: str) -> None:
        pass

    async def wait_for_agents(self) -> None:
        pass

    def get_incident_store(self) -> IncidentStore:
        return self._data.incident_store()  # The interfaces need a store to run

    def get_system_status(self) -> Dict[str, int]:
        return {AGENT_NAME: self._pending_trips}
