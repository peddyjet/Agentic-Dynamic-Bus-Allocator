import json
import random
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from camel.models import BaseModelBackend
from typing_extensions import Tuple
from reasoning.agent_interface.bus_validation import is_bus_valid
from reasoning.agents.QueueAgent import QueueAgent
from reasoning.agents.ToolLimitedChatAgent import ToolLimitedChatAgent
from reasoning.agents.prompts.asa_rejects import ASAReject
from reasoning.agents.prompts.system_messages import SYSTEM_MESSAGES
from reasoning.agents.tools.distance_calculator import distance_calculator
from reasoning.agents.tools.environment_tools import environment_tools
from reasoning.environment.Environment import Environment
from reasoning.models.agent_exposed_data import AgentExposedData
from reasoning.models.bus import Bus
from reasoning.models.inputs import AllocationContext
from reasoning.models.responses import AllocationResponse
from reasoning.models.timetabling import Trip

MAX_REJECTIONS = 5

class AllocationSubAgent(QueueAgent):
    def __init__(self, name: str, model: BaseModelBackend, data : AgentExposedData):
        super().__init__(agent=ToolLimitedChatAgent(
            system_message=SYSTEM_MESSAGES["asa"],
            model=model,
            tools=environment_tools(self)
        ), on_decided_step_handlers=[self.__on_step_complete], name=name, agent_response=AllocationResponse, stateless=True)
        self._environment = data.environment
        self._incidents = data.incident_store

        # Every rejection so far for each trip being allocated, as the agent itself is stateless
        self._rejections : Dict[int, List[str]] = {}
        self._notes : Dict[int, Optional[str]] = {}

        # Events
        self.actuate_allox = None
        self.cancel_trip = None
        self.trip_has_passengers = None

    def allocate_bus(self, trip_id: int, time: str, note=""):
        self._rejections.pop(trip_id, None)
        self._notes[trip_id] = note
        return self.__request_allocation(trip_id, time, note)

    def __request_allocation(self, trip_id: int, time: str, note=""):
        future = self._create_future()
        self._enqueue(("step", lambda: self.__get_prompt(trip_id, datetime.fromisoformat(time), note).model_dump_json(), future))
        return future

    def reject(self, trip_id: int, reasons: List[str]):
        """
        Asks the agent to reallocate a trip, given every rejection so far. After MAX_REJECTIONS failed allocations, the
        trip is left unallocated, meaning it is picked up again by the next periodic allocation.
        :param trip_id: The trip ID to reallocate
        :param reasons: Why the latest allocation was rejected, with one entry for each rejected bus
        """
        history = self._rejections.setdefault(trip_id, [])
        history.append("\n".join(reasons))

        if len(history) >= MAX_REJECTIONS:
            self._log_message(f"Giving up on trip {trip_id} for now, after {len(history)} rejected allocations")
            self._rejections.pop(trip_id)
            return None

        original = self._notes.get(trip_id)
        notes = ([original] if original else []) + history
        return self.__request_allocation(trip_id, self._environment().current_time.isoformat(), "\n".join(notes))

    def __get_prompt(self, trip_id: int, time: datetime, note=""):
        raw = self._environment().find_buses_on_trips()
        buckets = [(k, random.sample(v, len(v))) for k, v in raw.items()]

        # Only show valid buses
        filtered_buckets = list(map(lambda x: (x[0],
            list(filter(lambda bus: is_bus_valid(self._environment(), bus.id, trip_id)[0] is None, x[1]))), buckets))

        # Sort each bucket by the magnitude of delay, so that the agent sees the best buses first
        trip = self._environment().trips[trip_id]

        def lateness(bus : Bus) -> float:
            env = self._environment()
            earlier = [env.trips[i] for i in bus.current_trip_id_queue or []
                       if i in env.trips and env.trips[i].start_time(True) < trip.start_time(True)]
            if earlier:
                # Busy: it leaves from where its previous trip ends
                last = max(earlier, key=lambda t: t.end_time(True))
                free_at = last.end_time(True) + timedelta(seconds=bus.delay_seconds)
                position = last.calling_points[-1].stop
            elif bus.current_stop_id is not None:
                # Idle: it leaves now, from where it is
                free_at = env.current_time
                position = env.stops[bus.current_stop_id]
            else:
                return float("inf")  # position unknown, so list it last

            arrival = free_at + timedelta(seconds=float(distance_calculator(position, trip.calling_points[0].stop)))
            return max(0.0, (arrival - trip.start_time(True)).total_seconds())

        # Each entry is (bus, delay in seconds), so the agent can see how late each bus would be
        timed_buckets = [(k, sorted(((bus, lateness(bus)) for bus in buses), key=lambda entry: entry[1]))
                         for k, buses in filtered_buckets if buses]
        timed_buckets.sort(key=lambda bucket: bucket[1][0][1])

        # An unknown delay is sorted last, and given to the agent as null
        sorted_buckets = [(k, [(bus, None if delay == float("inf") else round(delay)) for bus, delay in entries])
                          for k, entries in timed_buckets]


        return AllocationContext(
            trip_id=trip_id,
            trip_info=self._environment().trips[trip_id].make_llm_friendly(),
            incidents=self._incidents().get_incidents(trip_id, time),
            note=note if note != "" else None,
            time=time.strftime("%H:%M"),
            bus_dict=dict(sorted_buckets)
        )

    def __on_step_complete(self, _, result : AllocationResponse):
        if result.cancel:
            if not result.safety_cancel and self.trip_has_passengers(result.trip_id):
                error = ASAReject.TripUnderWay
                self._log_message(f"Rejecting cancellation due to {error.name}")
                self.reject(result.trip_id, [str(error).format(trip_id=result.trip_id, bus_id=None)])
                return

            # As this is an ASA, it is constrained by what it is allowed to cancel.
            # A safety or legal cancellation stands even if a bus is available
            if not result.safety_cancel and any(is_bus_valid(self._environment(), bus_id, result.trip_id)[0] is None
                                                for bus_id in self._environment().buses):
                error = ASAReject.ImproperCancellation
                self._log_message(f"Rejecting cancellation due to {error.name}")
                self.reject(result.trip_id, [str(error).format(trip_id=result.trip_id, bus_id=None)])
                return

            # In this scenario, we are sure the trip is eligible for cancellation
            error : Optional[ASAReject] = self.cancel_trip(result.trip_id)
            if error is not None:
                self._log_message(f"Rejecting cancellation due to {error.name}")
                self.reject(result.trip_id, [str(error).format(trip_id=result.trip_id, bus_id=None)])
                return
            self._rejections.pop(result.trip_id, None)
            return

        reasons = []
        for bus_id in result.buses:
            error, error_trip = self.actuate_allox(bus_id, result.trip_id)
            if error == ASAReject.TripCancelled:
                # Nothing to reallocate, so the trip is dropped rather than retried
                self._log_message(f"Dropping trip {result.trip_id}, as it has been cancelled")
                break
            if error is not None:
                self._log_message(f"Rejecting bus {bus_id} due to {error.name}")
                reasons.append(str(error).format(bus_id=bus_id, trip_id=result.trip_id, conflicting_trip_id=error_trip))

        if reasons:
            self.reject(result.trip_id, reasons)
        else:
            self._rejections.pop(result.trip_id, None)
