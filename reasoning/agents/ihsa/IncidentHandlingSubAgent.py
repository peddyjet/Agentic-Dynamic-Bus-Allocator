import json
from datetime import datetime
from camel.models import BaseModelBackend
from camel.toolkits import FunctionTool
from reasoning.agents.QueueAgent import QueueAgent
from reasoning.agents.ToolLimitedChatAgent import ToolLimitedChatAgent
from reasoning.agents.prompts.asa_rejects import ASAReject
from reasoning.agents.prompts.ihsa_rejects import IHSAReject
from reasoning.agents.prompts.system_messages import SYSTEM_MESSAGES
import reasoning.agents.tools.environment_tools as e
from reasoning.models.agent_exposed_data import AgentExposedData
from reasoning.models.inputs import AllocationContext, IncidentHandlingContext
from reasoning.models.responses import IncidentResponse

class IncidentHandlingSubAgent(QueueAgent):
    def __init__(self, name: str, model: BaseModelBackend, data: AgentExposedData):
        super().__init__(agent=ToolLimitedChatAgent(
            system_message=SYSTEM_MESSAGES["ihsa"],
            model=model,
            tools=[
                e.trip_info_tool(self),
                e.calculate_distance_tool(self),
                e.trips_tool(self),
                self.__withdraw_bus_tool(),
                self.__allocate_bus_tool(),
                self.__remove_bus_tool(),
                self.__cancel_trip_tool()
            ]
        ), on_decided_step_handlers=[self.__on_step_complete], name=name, agent_response=IncidentResponse, stateless=True)
        self._environment = data.environment
        self._incidents = data.incident_store

        # Events
        self.cra_report = None
        self.cancel_trip = None
        self.remove_bus = None
        self.withdraw_bus = None
        self.refer_asa = None
        self.add_log = None

    def handle_incident(self, incident: str, time: datetime, note: str = ""):
        future = self._create_future()
        self._enqueue(("step", lambda: self.__get_prompt(incident, time, note).model_dump_json(), future))
        return future

    def reject(self, reason: IHSAReject, bus_id: int, trip_id: int, incident: str):
        note = str(reason).format(bus_id=bus_id, trip_id=trip_id)
        return self.handle_incident(incident, self._environment().current_time, note)

    def __on_step_complete(self, _, result : IncidentResponse):
        self.add_log(result.incident)


    def __get_prompt(self, incident: str, time: datetime, note: str = ""):
        return IncidentHandlingContext(
            incident=incident,
            services=list(map(lambda s: s.make_llm_friendly(), self._environment().services.values())),
            incidents=self._incidents().get_incidents(None, time),
            time=time.isoformat(),
            bus_dict=self._environment().find_buses_on_trips(),
            note=note if note != "" else None
        )

    def __allocate_bus_tool(self):
        @FunctionTool
        def allocate_bus(trip_id : int, notes : str = ""):
            """
            Will delegate the allocation of a trip to an Allocation Subagent, passing notes as additional context.
            :param trip_id: The ID of the trip to allocate
            :param notes: Additional context to pass to the Allocation Subagent
            :return  A generic success message if everything went well, otherwise an error message
            """

            self._log_message(f"Invoked allocate_bus with trip_id {trip_id} and notes {notes}")
            err = self.refer_asa(trip_id, False, notes)
            if err is not None: return str(err).format(trip_id=trip_id)
            return "success"
        return allocate_bus

    def __cancel_trip_tool(self):
        @FunctionTool
        def cancel_trip(trip_id : int):
            """
            Cancels the trip with the given trip ID.

            :param trip_id: ID of the trip to be cancelled.
            :return:  A generic success message if everything went well, otherwise an error message.
            """

            self._log_message(f"Invoked cancel_trip with trip_id {trip_id}")
            err = self.cancel_trip(trip_id)
            if err is not None: return str(err).format(trip_id=trip_id)
            return "success"
        return cancel_trip

    def __remove_bus_tool(self):
        @FunctionTool
        def remove_bus(bus_id: int, trip_id : int):
            """
            Relives a bus from the trip_id specified. This is refused if the bus has passengers on board for that trip.

            :param bus_id: ID of the bus to be relieved from the trip.
            :param trip_id: ID of the trip to remove the bus from.
            :return: A generic success message if everything went well, otherwise an error message.
            """

            self._log_message(f"Invoked remove_bus with bus_id {bus_id} and trip_id {trip_id}")
            err = self.remove_bus(bus_id, trip_id)
            if err is not None: return str(err).format(bus_id=bus_id, trip_id=trip_id)
            return "Success"
        return remove_bus

    def __withdraw_bus_tool(self):
        @FunctionTool
        def withdraw_bus(bus_id: int, emergency: bool = False):
            """
            Withdraws a bus from the network for the rest of the day. This automatically relieves it from all its trips,
            except that a bus with passengers on board finishes its current trip first, unless emergency is true.

            :param bus_id: ID of the bus to be withdrawn from the network.
            :param emergency: Use only when nobody can safely stay on board. Everyone is set down at the last stop called at.
            :return: A generic success message if everything went well, otherwise an error message.
            """

            self._log_message(f"Invoked withdraw_bus with bus_id {bus_id} and emergency {emergency}")
            err = self.withdraw_bus(bus_id, emergency)
            if err is not None: return str(err).format(bus_id=bus_id)
            return "Success"
        return withdraw_bus
