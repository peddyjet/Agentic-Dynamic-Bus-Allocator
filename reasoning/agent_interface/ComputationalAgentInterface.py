import threading
from datetime import timedelta
from typing import List, Dict
import asyncio
from events.event_bus import default_bus
from events.EventNames import EventNames
from reasoning.agents.QueueAgent import QueueAgent
from reasoning.agents.AgentPool import AgentPool
from reasoning.agents.asa.AllocationSubAgent import AllocationSubAgent
from reasoning.agents.cra.CentralReasoningAgent import CentralReasoningAgent
from reasoning.agents.ihsa.IncidentHandlingSubAgent import IncidentHandlingSubAgent
from reasoning.agents.prompts.asa_rejects import CAPACITY_ERROR_THRESHOLD, ASAReject
from reasoning.agents.prompts.cra_rejects import CRAReject
from reasoning.agents.prompts.ihsa_rejects import IHSAReject
from reasoning.environment.IncidentStore import IncidentStore
from reasoning.models.agent_exposed_data import AgentExposedData
from reasoning.models.incident import Incident, TimeStampedIncident
from reasoning.models.inputs import SimplifiedAllocationContext, IncidentHandlingReferral
from reasoning.agents.tools.distance_calculator import distance_calculator
from reasoning.models.timetabling import Trip


class ComputationalAgentInterface:
    """
    A computational interface for interacting with the Central Reasoning Agent (CRA) and its
    Allocation Sub Agents (ASAs), acting as the endpoint for all calls to get buses allocated and for
    incident reporting.
    """
    def __init__(self,
                data : AgentExposedData,
                asa_pool : AgentPool[AllocationSubAgent, SimplifiedAllocationContext],
                ihsa_pool : AgentPool[IncidentHandlingSubAgent, IncidentHandlingReferral],
                cra : CentralReasoningAgent):
        self._data = data
        self._asa_pool = asa_pool
        self._ihsa_pool = ihsa_pool
        self._cra = cra
        self._deploy_lock = threading.Lock()

    """
    The following functions are used to interact with the agentic system, as a human or simulator.
    """
    def allocate_relevant_trips(self, time_threshold : timedelta):
        """
        Allocates trips within the given time threshold
        :param time_threshold: The time threshold for trip allocation
        """
        queued = {i for b in self._data.environment().buses.values()
                  for i in (b.current_trip_id_queue or [])}

        trips = [t.id for t in self._data.environment().trips.values()
                 if t.start_time(True) < time_threshold + self._data.environment().current_time
                 and t.end_time(True) > self._data.environment().current_time
                 and t.id not in queued]
        if len(trips) == 0: return
        self._cra.allocate_bus(trips, self._data.environment().current_time)

    def allocate_buses(self, trip_ids : List[int]):
        """
        Allocates the buses of the given trip IDs
        :param trip_ids: The trip IDs to allocate buses for
        """
        self._cra.allocate_bus(trip_ids, self._data.environment().current_time)

    def send_log(self, msg : str):
        """
        Sends a log message to the CRA, allowing the CRA to write to the incident store, allocate,
         reallocate, or cancel services as needed.
        :param msg: The log message to send
        """

        self._cra.send_log(msg, self._data.environment().current_time)

    async def wait_for_agents(self):
        while self._cra.is_working() or self._asa_pool.any_working() or self._ihsa_pool.any_working():
            await asyncio.sleep(0.05)

    def get_incident_store(self) -> IncidentStore:
        """
        Retrieves the incident store associated with this computational agent interface.
        :return: The incident store
        """
        return self._data.incident_store()

    """
    The following functions are used to interact with other agents, and are called through programmatic tools.
    """
    def _step_asa(self, trip_id : int, is_cra : bool, note : str):
        """
        Steps an ASA in the ASA pool, allowing it to allocate buses or cancel the trip.
        This is to be provisioned to the CRA and IHSAs.
        :param trip_id: The trip ID to allocate
        :param is_cra: Whether the request is coming from the CRA or IHSA
        :param note: A note to give to the ASA
        :returns None if the request can be made, or a reject message upon failure
        """

        trip = self._data.environment().trips.get(trip_id)
        if trip is None:
            return IHSAReject.TripDoesntExist if not is_cra else CRAReject.TripDoesntExist
        self._asa_pool.step(SimplifiedAllocationContext(trip_id=trip_id,
                                                        time=self._data.environment().current_time.isoformat(),
                                                        note=note))
        return None

    def _step_ihsa(self, referral : IncidentHandlingReferral):
        """
        Steps an IHSA in the IHSA pool, allowing it to handle an incident.
        This is to be provisioned exclusively to the CRA.
        :param referral: The incident referral to give to the IHSA
        """
        self._ihsa_pool.step(referral)

    def _cra_report(self, report : str):
        """
        Reports an incident to the CRA, given by a subagent.
        :param report: The report to submit
        """
        self._cra.send_log(report, self._data.environment().current_time, True)

    """
    The following functions are used to interact with the environment, and are called by programmatic tools inside the
    various agents.
    """
    def _deploy_bus(self, bus_id : int, trip_id : int):
        """
        Deploys a bus to the environment, based off a decision made by an ASA.
        Returns nothing on a success, or a reject message upon failure.
        :param bus_id: The bus ID to deploy
        :param trip_id: The trip ID to deploy to
        """
        with self._deploy_lock:
            validation = self.__validate_bus_allocation(bus_id, trip_id)
            if validation[0] is not None: return validation

            bus = self._data.environment().buses[bus_id]

            if bus.current_trip_id_queue is None:
                bus.current_trip_id_queue = []

            trip = self._data.environment().trips[trip_id]
            is_interline = len(bus.current_trip_id_queue) > 0
            insert_at = len(bus.current_trip_id_queue)
            for i, queued_id in enumerate(bus.current_trip_id_queue):
                queued = self._data.environment().trips.get(queued_id)
                if queued and trip.start_time(True) < queued.start_time(True):
                    insert_at = i
                    break
            bus.current_trip_id_queue.insert(insert_at, trip_id)

        if is_interline:
            default_bus.emit(EventNames.INTERLINED)
        default_bus.emit(EventNames.ENVIRONMENT_CHANGED)
        return None, None

    def _remove_bus(self, bus_id : int, trip_id : int):
        """
            Removes a bus from a specific trip, based off a decision made by an IHSA.
            :param bus_id: The bus ID to relieve
            :param trip_id: The trip ID to relieve the bus from
            :returns: None if the removal is valid, otherwise an error message.
        """
        bus = self._data.environment().buses.get(bus_id)
        trip = self._data.environment().trips.get(trip_id)
        if bus is None:
            return IHSAReject.BusDoesntExist
        if trip is None:
            return IHSAReject.TripDoesntExist
        if not bus.current_trip_id_queue or trip_id not in bus.current_trip_id_queue:
            return IHSAReject.BusNotOnTrip
        bus.current_trip_id_queue.remove(trip_id)
        default_bus.emit(EventNames.ENVIRONMENT_CHANGED)
        return None

    def _withdraw_bus(self, bus_id : int):
        """
            Removes a bus from passenger service, based off a decision made by an IHSA.
            :param bus_id: The bus ID to relieve
            :returns: None if the removal is valid, otherwise an error message.
        """
        bus = self._data.environment().buses.get(bus_id)
        if bus is None:
            return IHSAReject.BusDoesntExist
        bus.current_trip_id_queue = []
        bus.faults.append(self._data.environment().current_time.isoformat() +
                          " Bus withdrawn by IHSA. Expires in 24 hours from the time of withdrawal.")
        default_bus.emit(EventNames.ENVIRONMENT_CHANGED)
        return None

    def _cancel_trip(self, trip_id : int):
        """
            Cancels a trip, based off a decision made by an IHSA.
            :param trip_id: The trip ID to cancel
            :returns: None if the cancellation is valid, otherwise an error message.
        """
        trip = self._data.environment().trips.get(trip_id)
        if trip is None:
            return IHSAReject.TripDoesntExist

        for bus in self._data.environment().buses.values():
            if trip_id in bus.current_trip_id_queue:
                bus.current_trip_id_queue.remove(trip_id)

        default_bus.emit(EventNames.TRIP_CANCELLED, trip_id=trip_id)
        default_bus.emit(EventNames.ENVIRONMENT_CHANGED)
        return None

    def _add_log(self, incident : Incident):
        self._data.incident_store().add_incident(TimeStampedIncident(
            summary=incident.summary,
            description=incident.description,
            actions=incident.actions,
            trips=incident.trips,
            buses=incident.buses,
            global_=incident.global_,
            expiry=incident.expiry,
            time=self._data.environment().current_time.isoformat()
        ))

    def __validate_bus_allocation(self, bus_id : int, trip_id : int):
        """
            Validates the allocation of buses to services, ensuring that the allocation is valid and
            that the buses are available for deployment.
            :param bus_id: The bus ID to validate
            :param trip_id: The trip ID to validate
            :returns: None if the allocation is valid, otherwise an error message. This is given as a tuple, with the
            first element being the error message, and the second element being the conflicting trip ID, if any.
        """

        bus = self._data.environment().buses.get(bus_id)
        if bus is None:
            return ASAReject.BusDoesntExist, None

        if len(bus.faults) > 0:
            return ASAReject.BusWithdrawn, None

        trip = self._data.environment().trips.get(trip_id)
        if trip is None:
            raise IndexError("No trips were found. This should not happen at line 77.")

        if bus.capacity < trip.average_passenger_loading() * CAPACITY_ERROR_THRESHOLD:
            return ASAReject.BusTooSmall, None

        if len(trip.calling_points) > 0:
            # Runs checks for if a bus is interlining
            for queued_trip_id in bus.current_trip_id_queue:
                queued_trip = self._data.environment().trips.get(queued_trip_id)
                if queued_trip is None:
                    continue

                if queued_trip.start_time(True) < trip.end_time(True) and queued_trip.end_time(True) > trip.start_time(True):
                    return ASAReject.BusConflict, queued_trip_id

                if not self.__validate_distance(queued_trip, trip):
                    return ASAReject.CannotDeadrun, queued_trip_id

            # Runs checks for if the bus can get from where it is now to what would be its first trip
            is_first_trip = all(
                trip.start_time(True) < self._data.environment().trips[i].start_time(True)
                for i in bus.current_trip_id_queue if i in self._data.environment().trips
            )
            if is_first_trip and bus.current_stop_id is not None and self._data.environment().current_time < trip.start_time(True):
                bus_position = self._data.environment().stops.get(bus.current_stop_id)
                if bus_position is None:
                    raise IndexError("No stops were found. This should not happen at line 95.")

                starting_calling_point = trip.calling_points[0]
                if self._data.environment().current_time + timedelta(seconds=distance_calculator(bus_position, starting_calling_point.stop)) > trip.start_time(True):
                    return ASAReject.CannotDeadrunToTrip, None



        return None, None

    def get_system_status(self):
        """
        Returns the status of every agent in the system, with how many items they are currently working on.
        :return a dictionary containing the status of each agent in the system, with how many items they are currently working on.
        """

        agents : Dict[str, QueueAgent] = \
            {self._cra.get_name(): self._cra, **self._asa_pool.demand_all_agents(), **self._ihsa_pool.demand_all_agents()}

        return {agent_name: agent.queue_size() for agent_name, agent in agents.items()}

    @staticmethod
    def __validate_distance(trip_a : Trip, trip_b : Trip):
        """
        Finds if it is viable to deadrun between two trips, based on the travel time between their starts and finishes.
        This is the same travel time agents are given by calculate_distance.
        :param trip_a: The first trip to check
        :param trip_b: The second trip to check
        :return true if it is viable, false otherwise
        """
        sooner = trip_a if trip_a.start_time(True) < trip_b.start_time(True) else trip_b
        later = trip_a if trip_a.end_time(True) > trip_b.end_time(True) else trip_b

        a = sooner.calling_points[-1].stop
        b = later.calling_points[0].stop

        time_diff = later.start_time(True) - sooner.end_time(True)
        return timedelta(seconds=float(distance_calculator(a, b))) <= time_diff
