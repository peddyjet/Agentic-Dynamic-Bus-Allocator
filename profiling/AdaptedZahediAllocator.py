from datetime import timedelta
from typing import List, Dict

from reasoning.environment.IncidentStore import IncidentStore
from reasoning.models.agent_exposed_data import AgentExposedData


class AdaptedZahediAllocator:
    """A BusAllocatorProtocol skeleton. Nothing is implemented yet, so no buses are allocated."""

    def __init__(self, data: AgentExposedData):
        self._data = data

    def allocate_relevant_trips(self, time_threshold: timedelta) -> None:
        pass  # TODO

    def allocate_buses(self, trip_ids: List[int]) -> None:
        pass  # TODO

    def send_log(self, msg: str) -> None:
        pass  # TODO

    async def wait_for_agents(self) -> None:
        pass  # TODO

    def get_incident_store(self) -> IncidentStore:
        return self._data.incident_store()  # The interfaces need a store to run

    def get_system_status(self) -> Dict[str, int]:
        return {}  # TODO
