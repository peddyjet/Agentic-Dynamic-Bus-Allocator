import json
import os
from datetime import datetime
from typing import Dict, List, Tuple
import numpy as np
from pydantic import BaseModel
import reasoning.models as m
from bustimes_importer.models.TripInstance import TripInstance
from bustimes_importer.models.Vehicle import Vehicle
from reasoning.environment.Environment import Environment

DENSITY_RADIUS_KM = 1.0
DENSITY_MIN = 0.5
DENSITY_MAX = 1.5

UNKNOWN_BUS_MODEL = "Unknown Bus"
# Dummy specifications for vehicle types missing from additional_bus_specs.json, typical of UK buses
UNKNOWN_DOUBLE_DECK_SPECS = {"capacity": 80, "length": 10.5, "height": 4.3}
UNKNOWN_COACH_SPECS = {"capacity": 53, "length": 12.0, "height": 3.6}
UNKNOWN_SINGLE_DECK_SPECS = {"capacity": 50, "length": 10.0, "height": 2.9}

# Relative to this file, so the program can be started from any folder
with open(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "additional_bus_specs.json"),
    "r", encoding="utf-8"
) as f:
    bus_specs = json.loads(f.read())["buses"]
    ADDITIONAL_BUS_SPECS = {}
    for bus in bus_specs:
        ADDITIONAL_BUS_SPECS[bus["name"]] = bus


class InternalCallingPoint(BaseModel):
    stop: m.network_graph.StopNode
    seconds_to_travel: float
    timestamp: datetime


def construct_environment(
    vehicles: List[Vehicle],
    trip_instances: List[TripInstance],
    date: datetime,
    depot_lat : float,
    depot_lon : float,
    log: bool = False,
) -> Environment:
    if log:
        print("     Converting vehicles to buses (3c/4)")
    buses = {}
    for vehicle in vehicles:
        if vehicle.withdrawn:
            continue

        buses[vehicle.id] = __vehicle_to_bus(vehicle)

    if log:
        print("     Converting trips to stops and services... (3d/4)")
    stops, services = __trip_instances_to_stops_and_services(trip_instances, date)
    stops[0] = m.network_graph.StopNode(id=0,
                                          name="Depot",
                                          latitude=depot_lat,
                                          longitude=depot_lon,
                                          is_depot=True,
                                          edges=[])

    if log:
        print("     Decomposing trips (3d/4)")
    trips = {}
    for service in services.values():
        for trip in service.trips:
            trips[trip.id] = trip

    starting_time = datetime(
        date.year, date.month, date.day, hour=4, minute=30, second=0
    )

    if log:
        print("     Computing stop densities (3e/4)")
    __compute_stop_densities(stops)

    if log:
        print("     Constructing Environment (3f/4)")
    return Environment(
        buses=buses,
        stops=stops,
        services=services,
        trips=trips,
        current_time=starting_time,
    )


def __compute_stop_densities(stops: Dict[int, m.network_graph.StopNode]):
    non_depot = [s for s in stops.values() if not s.is_depot]
    if not non_depot:
        return

    lats = np.radians([s.latitude for s in non_depot])
    lons = np.radians([s.longitude for s in non_depot])

    # Construct a matrix from the stop coordinates
    dlat = lats[:, None] - lats[None, :]
    dlon = lons[:, None] - lons[None, :]

    # Find the haversine distances in the stop matrices
    a = (
        np.sin(dlat / 2) ** 2
        + np.cos(lats[:, None]) * np.cos(lats[None, :]) * np.sin(dlon / 2) ** 2
    )
    distances = 6371.0 * 2 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))
    np.fill_diagonal(distances, np.inf)

    # Find how many stops are in the density matrix, and the relative density from the maximum
    counts = np.sum(distances <= DENSITY_RADIUS_KM, axis=1)
    max_count = counts.max() or 1
    densities = DENSITY_MIN + (counts / max_count) * (DENSITY_MAX - DENSITY_MIN)

    # Assign the densities to the stops
    for stop, density in zip(non_depot, densities):
        stop.density = float(density)


def __vehicle_to_bus(vehicle: Vehicle) -> m.bus.Bus:
    model = vehicle.vehicle_type.name
    specs = ADDITIONAL_BUS_SPECS.get(model)
    if specs is None:
        print(f"Warning: no specifications for '{model}' (vehicle {vehicle.reg}), using an {UNKNOWN_BUS_MODEL}")
        model = UNKNOWN_BUS_MODEL
        if vehicle.vehicle_type.coach:
            specs = UNKNOWN_COACH_SPECS
        elif vehicle.vehicle_type.double_decker:
            specs = UNKNOWN_DOUBLE_DECK_SPECS
        else:
            specs = UNKNOWN_SINGLE_DECK_SPECS

    return m.bus.Bus(
        model=model,
        reg_plate=vehicle.reg,
        capacity=specs["capacity"],
        power_mode=vehicle.vehicle_type.fuel or "diesel",
        length=specs["length"],
        double_deck=vehicle.vehicle_type.double_decker,
        coach=vehicle.vehicle_type.coach,
        faults=[],
        current_trip_id_queue=[],
        current_stop_id=0,
        height=specs["height"],
        id=vehicle.id,
    )


def __trip_instances_to_stops_and_services(
    instances: List[TripInstance], date: datetime
) -> Tuple[Dict[int, m.network_graph.StopNode], Dict[int, m.timetabling.Service]]:

    services: Dict[int, m.timetabling.Service] = {}
    stops: Dict[int, m.network_graph.StopNode] = {}

    codes = sorted({t.stop.atco_code for i in instances for t in i.times})
    stop_ids = {code: n for n, code in enumerate(codes, start=1)}

    for instance in instances:
        service_ref = services.get(instance.service.id)
        if service_ref is None:
            services[instance.service.id] = m.timetabling.Service(
                id=instance.service.id, route_name=instance.service.line_name, trips=[]
            )

        stop_nodes = __trip_times_to_stop_nodes(instance, stops, stop_ids)

        __create_edges_along_path(stop_nodes)

        calling_points = []
        for calling_point in stop_nodes:
            calling_points.append(
                m.timetabling.Trip.CallingPoint(
                    stop=calling_point.stop,
                    timestamp=datetime(
                        year=date.year,
                        month=date.month,
                        day=date.day,
                        hour=calling_point.timestamp.hour,
                        minute=calling_point.timestamp.minute,
                        second=calling_point.timestamp.second,
                    ),
                    passenger_loadings=[],
                )
            )

        trip = m.timetabling.Trip(
            service=services[instance.service.id],
            calling_points=calling_points,
            id=instance.id,
        )

        services[instance.service.id].trips.append(trip)

    for stop in stops.values():
        __consolidate_edges(stop)

    return stops, services


def __trip_times_to_stop_nodes(
    trip: TripInstance, existing_stops: Dict[int, m.network_graph.StopNode], stop_ids : Dict[str, int]
) -> List[InternalCallingPoint]:
    stop_nodes: List[InternalCallingPoint] = []
    for time in trip.times:
        node = existing_stops.get(stop_ids[time.stop.atco_code])
        if node is None:
            node = m.network_graph.StopNode(
                id=stop_ids[time.stop.atco_code],
                name=time.stop.name,
                latitude=time.stop.location[1],
                longitude=time.stop.location[0],
                is_depot=False,
                edges=[],
            )
            existing_stops[stop_ids[time.stop.atco_code]] = node

        arrival = (
            datetime.strptime(time.aimed_arrival_time, "%H:%M")
            if time.aimed_arrival_time is not None
            else None
        )

        departure = (
            datetime.strptime(time.aimed_departure_time, "%H:%M")
            if time.aimed_departure_time is not None
            else None
        )

        seconds_to_travel = (
            (departure - arrival).total_seconds()
            if arrival is not None and departure is not None
            else 0
        )

        timestamp = departure if departure is not None else arrival

        stop_nodes.append(
            InternalCallingPoint(
                stop=node, seconds_to_travel=seconds_to_travel, timestamp=timestamp
            )
        )
    return stop_nodes


def __create_edges_along_path(path: List[InternalCallingPoint]):
    for i in range(len(path) - 1):
        stop1 = path[i].stop
        stop2 = path[i + 1].stop
        seconds_to_travel = (path[i + 1].timestamp - path[i].timestamp).total_seconds()
        edge = m.network_graph.Edge(
            source=stop1, target=stop2, seconds_to_travel=max(0.0, seconds_to_travel)
        )
        stop1.edges.append(edge)


def __consolidate_edges(stop: m.network_graph.StopNode):
    """
    Consolidate edges between the same two stops into a single edge with the average travel time.
    This is necessary because the same edge may be traversed multiple times by different trips, even though they are both
    (very likely to be) traversing the same roads.
    """

    # Dictionary of edge name (<NAME> ::= <START>"-"<END>) to edge object.
    consolidated: Dict[str, m.network_graph.Edge] = {}

    # Count of how many edge names (<NAME>) have been consolodated so far, for the ad-hoc running mean calculation.
    counts: Dict[str, int] = {}
    
    for edge in stop.edges:
        edge_name = str(edge.source.id) + "-" + str(edge.target.id)
        existing = consolidated.get(edge_name)
        
        if existing is None:
            # Copy so the original (shared with the other stop) is never mutated
            consolidated[edge_name] = edge.model_copy()
            counts[edge_name] = 1
            continue

        counts[edge_name] += 1
        # Running mean: new_mean = mean + (x - mean) / n
        existing.seconds_to_travel += (
            edge.seconds_to_travel - existing.seconds_to_travel
        ) / counts[edge_name]

    stop.edges = list(consolidated.values())
