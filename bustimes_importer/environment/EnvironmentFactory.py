from concurrent.futures import as_completed
from concurrent.futures.thread import ThreadPoolExecutor
from datetime import datetime
from typing import List, Dict, Optional
from pydantic import TypeAdapter
from bustimes_importer.environment.BusTimesApiClient import BusTimesApiClient
from bustimes_importer.environment.environment_constructor import construct_environment
from bustimes_importer.models.TripInstance import TripInstance, TripService
from bustimes_importer.models.Vehicle import Vehicle
from bustimes_importer.models.VehicleJourney import VehicleJourney

class EnvironmentFactory:
    """
    Fetches real-world bus data using the BusTimes API, under the MPL-2.0 and Open Government Licenses.
    These are then converted into the environment which can be understood by the agent orchestrator.

    Where available, ground truth data is pulled from the API, usable as an evaluation metric.

    The National Operator Code required by the constructor corresponds to the four-character code issued to bus companies
    to identify themselves in the Bus Open Data Service (BODS). For example, Brylaine Travel (the local operator of Boston,
    England) uses the code "BRYL".
    """

    def __init__(self, national_operator_code: str, date : datetime, depot_lat : float, depot_lon : float, uri : str = "https://bustimes.org/api/", log : bool = False, api_client : Optional[BusTimesApiClient] = None, include_buses : bool = True):
        self._noc = national_operator_code
        self._uri = uri
        self._date = date
        self.__formatted_time = self._date.strftime("%Y-%m-%d")
        self.log = log
        self._client = api_client if api_client is not None else BusTimesApiClient(uri)

        # Without buses, only the stops, services and trips are imported, so no bus specifications are needed.
        # The vehicles are still needed to find the trips which were recorded on the date.
        vehicles = self._get_vehicles()
        self._vehicle_journeys = self._get_vehicle_journeys(vehicles)
        self._environment = construct_environment(vehicles if include_buses else [], self._get_trips(), date, depot_lat, depot_lon, log)

        if self.log:
            print("     Creating ground truths... (3g/4)")
        self._ground_truths = []
        for journey in self._vehicle_journeys:
            if not include_buses or journey.trip_id not in self._environment.trips:
                continue
            self._ground_truths.append((journey, self._environment.buses[journey.vehicle.id]))

    def _get_vehicles(self) -> List[Vehicle]:
        if self.log:
            print("     Fetching vehicles... (3a/4)")
        vehicles = self._client.get_json(f"vehicles/?operator={self._noc}&limit=10000")["results"]
        vehicles_filtered = [v for v in vehicles if v["vehicle_type"] is not None and v["withdrawn"] is not True]
        return TypeAdapter(list[Vehicle]).validate_python(vehicles_filtered)

    def _get_vehicle_journeys(self, vehicles : List[Vehicle]) -> List[VehicleJourney]:
        if self.log:
            print("     Fetching vehicle journeys... (3f/4)")

        journeys = []
        for vehicle in vehicles:
            url = f"vehiclejourneys/?limit=10000&vehicle={vehicle.id}&date={self.__formatted_time}"
            while url is not None:  # The API returns 10 journeys per page, whatever the limit
                journeys_json = self._client.get_json(url)
                journeys.extend(TypeAdapter(list[VehicleJourney]).validate_python(journeys_json["results"]))
                url = journeys_json["next"]

        return journeys

    def _get_trips(self) -> List[TripInstance]:
        if self.log:
            print("     Fetching trips... (3b/4) [Note: This can take a while]")

        # A slug of various points of data has been paired to the trip ID, to avoid duplicates.
        trip_data_to_id : Dict[str, Optional[int]] = {}
        create_trip_data_slug = lambda r: r["ticket_machine_code"] + r["start"] + r["end"] + r["headsign"]

        trip_request_queue = [self._uri + f"trips/?limit=1000&operator={self._noc}&date={self.__formatted_time}"]
        while len(trip_request_queue) > 0:
            url = trip_request_queue.pop()
            trips_json = self._client.get_json(url)
            results = trips_json["results"]
            for result in results:
                data_slug = create_trip_data_slug(result)

                if trip_data_to_id.get(data_slug) is None:
                    trip_data_to_id[data_slug] = result["id"]

            if trips_json["next"] is not None:
                trip_request_queue.append(trips_json["next"])

        # Only the recorded trips are used, as BusTimes unlinks and removes trips from superseded timetables.
        route_names = {j.trip_id: j.route_name for j in self._vehicle_journeys if j.trip_id is not None}
        if self.log:
            print(f"     {self._noc}: {len(self._vehicle_journeys)} journeys recorded, covering {len(route_names)} "
                  f"trips ({len(trip_data_to_id)} trips are listed for this date)")

        # Because of how many requests need sending, threading is needed here.
        with ThreadPoolExecutor(max_workers=12) as pool:
            futures = [pool.submit(self._get_trip, t) for t in route_names]
        final_results = []
        for f in futures:
            final_results.append(f.result())

        trips = [trip for trip in final_results if trip is not None]

        # Trips which have lost their service are grouped by route name, using negative IDs as these are not real services
        unlinked_names = sorted({route_names[trip.id] for trip in trips if trip.service is None})
        for trip in trips:
            if trip.service is None:
                name = route_names[trip.id]
                trip.service = TripService(id=-1 - unlinked_names.index(name), line_name=name)
        return trips

    def _get_trip(self, trip_id : int) -> TripInstance | None:
        trip_json = self._client.get_json(f"trips/{trip_id}/")
        # A vehicle can also be recorded on another operator's trips.
        if trip_json["operator"] is not None and trip_json["operator"]["noc"] != self._noc:
            return None

        # Trips not linked to a service can have either a null service, or a service with a null ID.
        service = trip_json["service"]
        if service is not None and service["id"] is None:
            trip_json = {**trip_json, "service": None}

        return TypeAdapter(TripInstance).validate_python(trip_json)

    def get_environment(self):
        return self._environment

    def get_ground_truths(self):
        return self._ground_truths
