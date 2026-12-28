from datetime import timedelta
from typing import List, Dict

from reasoning.environment.IncidentStore import IncidentStore
from reasoning.models.agent_exposed_data import AgentExposedData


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
    with that of ADBAS, we will be allocating it ten minutes prior, based off the prediction of where the bus
    will be at dispatch time. The first two hours of buses will be allocated to trips by capacity-fit alone,
    to prevent the allocator from being starved of buses at the beginning of the day.

    However, unlike Zahedi et al., ADBAS does not rely on a hub and spoke model, and also assumes each
    route has varying passenger demand with a diverse bus fleet.
    Therefore, an adpotation of Zahedi's allocator is needed to allow for a fair comparison.
    In specific:
        - If a bus does not originate from the hub, it will be allocated the nearest bus at the time which can legally and ethically complete the route.
        - Support deadrunning buses, which Zahedi's allocator does not support outside of bay movements.
        - Support for a diverse bus fleet, through the filtering of illegal or innapropriate buses due to insufficient capacity. Use capacity-best fit as a tiebreaker.
        - If no buses are perfectly suitable, then allow for innapropriate capacity buses. If still impossible, cancel the route outright.
    """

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
