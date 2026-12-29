import threading
from datetime import timedelta
from typing import List, Dict
import asyncio
from events.event_bus import default_bus
from events.EventNames import EventNames
from reasoning.agent_interface.bus_validation import is_bus_valid
from reasoning.agents.QueueAgent import QueueAgent
from reasoning.agents.AgentPool import AgentPool
from reasoning.agents.asa.AllocationSubAgent import AllocationSubAgent
from reasoning.agents.cra.CentralReasoningAgent import CentralReasoningAgent
from reasoning.agents.ihsa.IncidentHandlingSubAgent import IncidentHandlingSubAgent
from reasoning.agents.prompts.asa_rejects import ASAReject
from reasoning.agents.prompts.cra_rejects import CRAReject
from reasoning.agents.prompts.ihsa_rejects import IHSAReject
from reasoning.environment.IncidentStore import IncidentStore
from reasoning.models.agent_exposed_data import AgentExposedData
from reasoning.models.bus import Bus
from reasoning.models.incident import Incident, TimeStampedIncident
from reasoning.models.inputs import SimplifiedAllocationContext, IncidentHandlingReferral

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
        self._cancelled_trips = []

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
                 and t.id not in queued
                 and t.id not in self._cancelled_trips]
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

        if trip_id in self._cancelled_trips:
            return IHSAReject.TripCancelled if not is_cra else CRAReject.TripCancelled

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
            if trip_id in self._cancelled_trips:
                return ASAReject.TripCancelled, None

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
        if self.__is_carrying(bus, trip_id):
            return IHSAReject.BusHasPassengers
        bus.current_trip_id_queue.remove(trip_id)
        default_bus.emit(EventNames.ENVIRONMENT_CHANGED)
        return None

    def _withdraw_bus(self, bus_id : int, emergency : bool = False):
        """
            Removes a bus from passenger service, based off a decision made by an IHSA.
            A bus with passengers on board finishes its current trip first, unless it is an emergency.
            :param bus_id: The bus ID to relieve
            :param emergency: Whether nobody can safely stay on board
            :returns: None if the removal is valid, otherwise an error message.
        """
        bus = self._data.environment().buses.get(bus_id)
        if bus is None:
            return IHSAReject.BusDoesntExist
        current_trip_id = bus.current_trip_id_queue[0] if bus.current_trip_id_queue else None
        carrying = self.__is_carrying(bus, current_trip_id)
        if carrying and not emergency:
            bus.current_trip_id_queue = [current_trip_id]
        else:
            if carrying:
                self.__set_down(bus, current_trip_id)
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
            if self.__is_carrying(bus, trip_id):
                self.__set_down(bus, trip_id)
            if trip_id in (bus.current_trip_id_queue or []):
                bus.current_trip_id_queue.remove(trip_id)

        self._cancelled_trips.append(trip_id)
        default_bus.emit(EventNames.TRIP_CANCELLED, trip_id=trip_id)
        default_bus.emit(EventNames.ENVIRONMENT_CHANGED)
        return None

    def trip_has_passengers(self, trip_id : int):
        """
            Whether any bus is carrying passengers for a trip.
            :param trip_id: The trip ID to check
        """
        return any(self.__is_carrying(bus, trip_id) for bus in self._data.environment().buses.values())

    @staticmethod
    def __is_carrying(bus : Bus, trip_id : int):
        """
            A bus is carrying for a trip if that trip is first in its queue and it has passengers on board.
        """
        return bool(bus.current_trip_id_queue) and bus.current_trip_id_queue[0] == trip_id \
            and round(bus.current_passengers) > 0

    def __set_down(self, bus : Bus, trip_id : int):
        """
            Makes everyone get off at the last stop the bus called at on the trip, to wait for another bus.
            :param bus: The bus to empty
            :param trip_id: The trip ID the bus is carrying passengers for
        """
        environment = self._data.environment()
        called_at = [cp for cp in environment.trips[trip_id].calling_points
                     if bus.id in cp.served_by and not environment.stops[cp.stop.id].is_depot]
        if not called_at:
            return  # The bus has not called anywhere on this trip, so there is nowhere to set down

        cp = called_at[-1]
        count = round(bus.current_passengers)
        cp.waiting_passengers += count
        cp.set_down += count
        bus.current_passengers = 0.0
        default_bus.emit(EventNames.LOG_MESSAGE, source="CAI",
                         message=f"Set down {count} passenger(s) from bus {bus.reg_plate} (ID {bus.id}) at "
                                 f"{cp.stop.name} (Stop ID {cp.stop.id}) on trip {trip_id}")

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
        return is_bus_valid(self._data.environment(), bus_id, trip_id)

    def get_system_status(self):
        """
        Returns the status of every agent in the system, with how many items they are currently working on.
        :return a dictionary containing the status of each agent in the system, with how many items they are currently working on.
        """

        agents : Dict[str, QueueAgent] = \
            {self._cra.get_name(): self._cra, **self._asa_pool.demand_all_agents(), **self._ihsa_pool.demand_all_agents()}

        return {agent_name: agent.queue_size() for agent_name, agent in agents.items()}
