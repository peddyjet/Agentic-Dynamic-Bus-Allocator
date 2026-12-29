import random
from datetime import datetime, timedelta
from typing import Optional, List
from events.EventNames import EventNames
from events.event_bus import default_bus
from reasoning.agent_interface.BusAllocatorProtocol import BusAllocatorProtocol
from reasoning.agents.tools.distance_calculator import distance_calculator
from reasoning.environment.Environment import Environment
from reasoning.models.bus import Bus
from reasoning.models.timetabling import Trip
from simulator.surge_generator import surge_generator
from simulator.demand_generator import generate_demand

"""
Note: almost all of these hyperparameters are for ADBAS1 -- the original stochastic allocator.
Only traffic is used in ADBAS2, and even then only for the purposes of generating a delay for the bus to be late to its next trip.
"""
MAX_LOADING_HISTORY = 20
ALLOCATION_INTERVAL = timedelta(minutes=10)
ALLOCATION_LOOKAHEAD = timedelta(hours=1, minutes=30)
LOADING_SNAPSHOT_INTERVAL = timedelta(hours=1)
SURGE_INTERVAL_SECONDS = 7200.0
INITIAL_LOADING_SAMPLES = 5
INITIAL_PAX_MIN = 2.0
INITIAL_PAX_MAX = 20.0
TRAFFIC_DELAY_STD = 4.0
TRAFFIC_DELAY_STEP_BASE = 40.0
DEFAULT_AVG_PAX = 6.0
PAX_DEMAND_VARIATION_MIN = 0.5
PAX_DEMAND_VARIATION_MAX = 1.5
PAX_DEMAND_SCALE = 0.3
ALIGHT_FRACTION_MIN = 0
ALIGHT_FRACTION_MAX = 0.75
SURGE_TRIGGER_SALT = 1
SURGE_PARAMS_SALT = 2

class SimulationManager:
    def __init__(self, environment: Environment, cai: BusAllocatorProtocol,
                 step_seconds: int = 60, seed: int = 36):
        self._environment = environment
        self._cai = cai
        self._paused = False
        self._force_pause = False
        self.step_seconds = step_seconds
        self._seed = seed
        self._last_allocation_time = environment.current_time
        self._stranding_notified: set = set()
        self._cancelled_trip_ids: set = set()
        self._no_show_notified: set = set()
        self._heading_for: dict = {}  # Bus ID : Trip ID
        self._last_seen_at: dict = {}  # Bus ID : Stop last seen at ID

        generate_demand(self._environment, self._seed)

        default_bus.subscribe(EventNames.AGENT_BUSY, self.__assess_agent_business)
        default_bus.subscribe(EventNames.TRIP_CANCELLED, self.__on_trip_cancelled)

    def is_paused(self):
        return self._paused or self._force_pause

    def toggle_pause(self):
        self._paused = not self._paused

    def tick(self):
        if self.is_paused():
            return

        # Increment the time
        self._environment.current_time += timedelta(seconds=self.step_seconds)

        # If ten mins have passed, allocate and trips to the CRA
        if self._environment.current_time - self._last_allocation_time >= ALLOCATION_INTERVAL:
            self._cai.allocate_relevant_trips(ALLOCATION_LOOKAHEAD)
            self._last_allocation_time = self._environment.current_time


        # Accumulate waiting passengers at calling points every tick
        self.__release_due_passengers()
        self.__check_no_shows()

        # Make buses get delayed
        self.__apply_traffic_variation()

        # Issue a random surge around every two hours
        current_time = self._environment.current_time
        time_salt = current_time.hour * 3600 + current_time.minute * 60 + current_time.second
        surge_rng = self.__rng(time_salt, SURGE_TRIGGER_SALT)
        if (not self._environment.pre_compute_demand and
            surge_rng.random() < self.step_seconds / SURGE_INTERVAL_SECONDS):
            self.__issue_surge()

        self.sync()

    def sync(self):
        current_time = self._environment.current_time
        changed = False

        for bus in self._environment.buses.values():
            if self.__sync_bus(bus, current_time):
                changed = True

        if changed:
            default_bus.emit(EventNames.ENVIRONMENT_CHANGED)

    def __rng(self, *keys: int) -> random.Random:
        h = self._seed
        for k in keys:
            h ^= k * 2654435761
        return random.Random(h & 0xFFFFFFFF)

    def __issue_surge(self):
        current_time = self._environment.current_time
        time_bucket = current_time.hour * 3600 + current_time.minute * 60 + current_time.second
        rng = self.__rng(time_bucket, SURGE_PARAMS_SALT)
        surge_generator(self._cai, self._environment, rng.random(), rng.random(), rng.random())

    def __apply_traffic_variation(self):
        current_time = self._environment.current_time
        time_bucket = current_time.hour * 3600 + current_time.minute * 60 + current_time.second

        for bus in self._environment.buses.values():
            if not bus.current_trip_id_queue:
                continue

            density = 1.0
            if bus.current_stop_id is not None:
                stop = self._environment.stops.get(bus.current_stop_id)
                if stop is not None:
                    density = stop.density

            rng = self.__rng(bus.id, time_bucket)
            std = TRAFFIC_DELAY_STD * density * (self.step_seconds / TRAFFIC_DELAY_STEP_BASE)
            delta = rng.gauss(0, std)
            bus.delay_seconds = max(0.0, bus.delay_seconds + delta)

    def __release_due_passengers(self):
        now = self._environment.current_time
        for trip in self._environment.trips.values():
            for cp in trip.calling_points:
                if self._environment.pre_compute_demand:
                    while cp.arrived < len(cp.arrivals) and cp.arrivals[cp.arrived][0] <= now:
                        cp.waiting_passengers += cp.arrivals[cp.arrived][1]
                        cp.arrived += 1
                elif not cp.released and cp.timestamp <= now:
                    cp.released = True
                    cp.waiting_passengers += cp.drawn_passengers

    def __on_trip_cancelled(self, trip_id: int):
        self._cancelled_trip_ids.add(trip_id)

    def __check_no_shows(self):
        allocated_trip_ids = {
            trip_id
            for bus in self._environment.buses.values()
            if bus.current_trip_id_queue
            for trip_id in bus.current_trip_id_queue
        }

        for trip in self._environment.trips.values():
            if trip.id in self._no_show_notified:
                continue

            if trip.id in self._cancelled_trip_ids:
                continue

            if self._environment.current_time >= trip.start_time(as_date=True):
                if trip.id not in allocated_trip_ids:
                    self._no_show_notified.add(trip.id)
                    default_bus.emit(EventNames.NO_SHOW)

    def __assess_agent_business(self, agent: str, queue_depth: int):
        system_status = self._cai.get_system_status()
        self._force_pause = any(v > 0 for v in system_status.values()) if system_status else queue_depth > 0

    def __sync_bus(self, bus: Bus, current_time: datetime):
        original_stop = bus.current_stop_id
        original_queue_len = len(bus.current_trip_id_queue) if bus.current_trip_id_queue else 0

        if bus.current_stop_id is not None:
            self._last_seen_at[bus.id] = bus.current_stop_id

        if not bus.current_trip_id_queue:
            self._heading_for.pop(bus.id, None)
            return False

        queue: List[int] = bus.current_trip_id_queue
        current_trip: Optional[Trip] = None

        # Whilst the bus needs to do a trip
        while queue:
            trip = self._environment.trips[queue[0]]
            self.__set_off_for(bus, trip, current_time)
            delay = timedelta(seconds=bus.delay_seconds)
            # If the trip has (or should have) finished,
            if current_time >= trip.end_time(as_date=True) + delay:
                self.__serve_due_calls(bus, trip)
                queue.pop(0)
                self._no_show_notified.add(trip.id)
                self._stranding_notified.discard((bus.id, trip.id))
                bus.current_stop_id = trip.calling_points[-1].stop.id
                if not queue:
                    delay = timedelta(0)
                    bus.delay_seconds = 0.0
            else:
                current_trip = trip
                break

        # If the trip queue still has trips in,
        if queue:
            trip = current_trip or self._environment.trips[queue[0]]
            trip_start = trip.start_time(as_date=True) + delay

            if current_time >= trip_start:
                bus.current_stop_id = self.__find_stop_at_time(trip, current_time, delay)
            else:
                bus.current_stop_id = self.__run_deadrun(bus, trip, current_time)

            if current_trip is not None:
               self.__serve_due_calls(bus, current_trip)

        return bus.current_stop_id != original_stop or len(queue) != original_queue_len

    def __set_off_for(self, bus: Bus, trip: Trip, current_time: datetime):
        """The first time a trip is at the front of a bus's queue, charge the bus for driving to its start"""
        if self._heading_for.get(bus.id) == trip.id:
            return
        self._heading_for[bus.id] = trip.id

        # A bus already on the road has no current stop, so measure from the last one it was at
        stop_id = bus.current_stop_id if bus.current_stop_id is not None else self._last_seen_at.get(bus.id)
        if stop_id is None:
            return
        drive_seconds = distance_calculator(self._environment.stops[stop_id], trip.calling_points[0].stop)
        late_seconds = (current_time - trip.start_time(as_date=True)).total_seconds() + drive_seconds
        bus.delay_seconds = max(0.0, float(late_seconds))

    @staticmethod
    def __recorded_set_downs(bus: Bus, calling_point) -> int:
        """If a full bus left people behind, fewer are on board than the file planned, so set down the same share"""
        if calling_point.planned_on_board == 0:
            return 0
        share = calling_point.outtake / calling_point.planned_on_board
        on_board = int(bus.current_passengers)
        return min(on_board, round(on_board * share))

    def _handle_stop_arrival(self, bus: Bus, calling_point, trip: Trip):
        stop_id = calling_point.stop.id
        stop = self._environment.stops.get(stop_id)
        if stop is None or stop.is_depot:
            return

        default_bus.emit(EventNames.DELAY_RECORDED, delay_seconds=bus.delay_seconds)

        if self._environment.pre_compute_demand:
            bus.current_passengers -= self.__recorded_set_downs(bus, calling_point)
        else:
            rng = self.__rng(bus.id, stop_id)
            alight_fraction = rng.uniform(ALIGHT_FRACTION_MIN, ALIGHT_FRACTION_MAX)
            bus.current_passengers = round(max(0.0, bus.current_passengers * (1.0 - alight_fraction)))

        remaining = bus.capacity - bus.current_passengers
        boarded = round(min(calling_point.waiting_passengers, remaining))
        bus.current_passengers += boarded
        calling_point.waiting_passengers = max(0.0, calling_point.waiting_passengers - boarded)

        if calling_point.waiting_passengers > 0 and bus.current_passengers >= bus.capacity:
            left_behind = round(calling_point.waiting_passengers)
            key = (bus.id, trip.id)
            if key not in self._stranding_notified:
                self._stranding_notified.add(key)
                default_bus.emit(EventNames.ABANDONED_PASSENGER, count=left_behind)
                self._cai.send_log(
                    f"Bus {bus.reg_plate} (ID {bus.id}) left behind {left_behind} passenger(s) at "
                    f"{stop.name} (Stop ID {stop_id}) on route {trip.service.route_name} "
                    f"(Trip ID {trip.id}). Bus was at capacity ({bus.capacity})."
                )

    @staticmethod
    def __find_stop_at_time(trip: Trip, current_time: datetime, delay: timedelta = timedelta(0)):
        last_stop_id = None
        for cp in trip.calling_points:
            if current_time >= cp.timestamp + delay:
                last_stop_id = cp.stop.id
            else:
                break
        return last_stop_id

    def __serve_due_calls(self, bus: Bus, trip: Trip):
        now = self._environment.current_time
        delay = timedelta(seconds=bus.delay_seconds)
        for cp in trip.calling_points:
            if cp.timestamp + delay > now:
                break
            if bus.id not in cp.served_by:
                cp.served_by.add(bus.id)
                cp.served = True
                self._handle_stop_arrival(bus, cp, trip)

    def __run_deadrun(self, bus: Bus, trip: Trip, current_time: datetime):
        first_stop = trip.calling_points[0].stop
        trip_start = trip.start_time(as_date=True) + timedelta(seconds=bus.delay_seconds)

        current_stop = (
            self._environment.stops.get(bus.current_stop_id)
            if bus.current_stop_id is not None
            else None
        )

        if current_stop is None:
            travel_seconds = 0.0
        else:
            travel_seconds = distance_calculator(current_stop, first_stop)

        depart_time = trip_start - timedelta(seconds=travel_seconds)

        if current_time >= depart_time:
            return None
        return bus.current_stop_id
