from datetime import datetime
import numpy as np
from pydantic import BaseModel
from reasoning.models.network_graph import StopNode
from typing import List, Set, Tuple

class Service(BaseModel):
    id: int
    route_name: str
    trips: List["Trip"]

    def make_llm_friendly(self):
        return LLMFriendlyService(
            id=self.id,
            route_name=self.route_name,
            trips=list(map(lambda c: c.id, self.trips))
        )

class LLMFriendlyService(BaseModel):
    id: int
    route_name: str
    trips: List[int]

class Trip(BaseModel):
    class CallingPoint(BaseModel):
        stop: StopNode
        timestamp: datetime
        expected_passengers: float = 0.0
        drawn_passengers: int = 0
        released: bool = False # If the bus should have already left this stop
        served: bool = False # If any bus has served this stop
        served_by: Set[int] = set() # IDs of the buses which have served this stop
        set_down: int = 0 # How many were made to get off here before their destination
        waiting_passengers: float = 0.0
        arrivals: List[Tuple[datetime, int]] = [] # From a .adbas2: (time, how many turn up)
        arrived: int = 0 # How many of those arrivals have happened
        outtake: int = 0 # From a .adbas2: how many get off here
        planned_on_board: int = 0 # From a .adbas2: how many it has on board on arrival

        def average_pax(self):
            return self.expected_passengers

    id: int
    service: Service
    calling_points: List[CallingPoint]

    def average_passenger_loading(self):
        averages = np.array([c.average_pax() for c in self.calling_points], dtype=float)
        return float(np.mean(averages) if averages.size > 0 else 0)

    def start_time(self, as_date = False):
        if as_date:
            return self.calling_points[0].timestamp\
            if len(self.calling_points) > 0 else (datetime(year=1970, month=1, day=1))
        else:
            return self.calling_points[0].timestamp.strftime("%H:%M:%S") \
            if len(self.calling_points) > 0 else (datetime(year=1970, month=1, day=1)).strftime("%H:%M:%S")

    def end_time(self, as_date = False):
        if as_date:
            return self.calling_points[len(self.calling_points) - 1].timestamp\
            if len(self.calling_points) > 0 else (datetime(year=1970, month=1, day=1))
        else:
            return self.calling_points[len(self.calling_points) - 1].timestamp.strftime("%H:%M:%S") \
                if len(self.calling_points) > 0 else (datetime(year=1970, month=1, day=1)).strftime("%H:%M:%S")

    def make_llm_friendly(self):
        start_time = self.start_time()
        end_time = self.end_time()

        return LLMFriendlyTrip(
            id=self.id,
            service_id=self.service.id,
            route_name=self.service.route_name,
            start_time=start_time,
            end_time=end_time,
            calling_points=list(map(lambda c: LLMFriendlyTrip.CallingPoint
            (stop_id=c.stop.id,
             stop_name=c.stop.name,
             timestamp=c.timestamp.strftime("%H:%M:%S"),
             average_passenger_load=c.average_pax()
             ), self.calling_points))
        )

class LLMFriendlyTrip(BaseModel):
    class CallingPoint(BaseModel):
        stop_id : int
        stop_name : str
        timestamp : str
        average_passenger_load : float

    id: int
    service_id: int
    route_name: str
    start_time: str
    end_time: str
    calling_points: List[CallingPoint]

Service.model_rebuild()
Trip.model_rebuild()
