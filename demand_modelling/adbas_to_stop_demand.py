import csv
import datetime
import io
import os
from typing import List, NamedTuple, Tuple
from urllib.parse import parse_qs, urlsplit

from pyproj import Transformer
from scipy.spatial import KDTree

from bustimes_importer.environment.BusTimesBytesClient import BusTimesBytesClient
from bustimes_importer.environment.BusTimesCachingClient import read_cache
from bustimes_importer.environment.EnvironmentFactory import EnvironmentFactory
from reasoning.environment.Environment import Environment


class OAStopLink(NamedTuple):
    """One row of a .oa-adbas.csv or .adbas-oa.csv file."""
    output_area: str
    urban_rural: str
    easting: float
    northing: float
    population: int
    stop_id: int


def _parse_links(csv_contents: str) -> List[OAStopLink]:
    """Convert the contents of a .oa-adbas.csv or .adbas-oa.csv file into an array, without the header row."""
    rows = [row for row in csv.reader(csv_contents.splitlines()) if row]  # Ignore blank lines
    return [OAStopLink(row[0], row[1], float(row[2]), float(row[3]), int(row[4]), int(row[5]))
            for row in rows[1:]]


def _load_environment(adbas_contents: bytes, env_config: dict) -> Environment:
    """Convert the contents of a .adbas cache into an incomplete (bus-less) Environment object."""
    factory = EnvironmentFactory(
        env_config["national_operator_code"], datetime.datetime(**env_config["date"]),
        env_config["depot"]["latitude"], env_config["depot"]["longitude"],
        log=True, api_client=BusTimesBytesClient(adbas_contents), include_buses=False)
    return factory.get_environment()


def _env_config_of(adbas_contents: bytes, env_config: dict) -> dict:
    """Copy env_config, replacing the operator and date with those which the .adbas cache was created for."""
    for key in read_cache(io.BytesIO(adbas_contents)):
        url = urlsplit(key)
        query = parse_qs(url.query)
        if url.path.endswith("/trips/") and "operator" in query and "date" in query:
            date = datetime.date.fromisoformat(query["date"][0])
            return {**env_config, "national_operator_code": query["operator"][0],
                    "date": {"year": date.year, "month": date.month, "day": date.day}}
    raise ValueError("Could not find the operator and date of a .adbas cache")

def trips_from_stops(env : Environment, stop_ids : List[int]) -> List[int]:
    trips = []
    for trip in env.trips.values():
        for cp in trip.calling_points:
            if cp.stop.id in stop_ids:
                trips.append(trip.id)
                break
    return trips

def find_target_trip_proportion(target_environment: Environment, target_oa_to_stop : List[OAStopLink],
    oa : str, others: List[Tuple[Environment, List[OAStopLink]]]) -> float:
    target_stops = [record.stop_id for record in target_oa_to_stop if record.output_area == oa]
    target_trips = trips_from_stops(target_environment, target_stops)
    total_trips = len(target_trips)
    for other_env, other_oa_to_stop in others:
        other_stops = [record.stop_id for record in other_oa_to_stop if record.output_area == oa]
        other_trips = trips_from_stops(other_env, other_stops)
        total_trips += len(other_trips)
    if total_trips == 0:
        return 0.0
    return len(target_trips) / total_trips


def compute_stop_demand(target_environment: Environment, target_oa_to_stop: List[OAStopLink],
                        others: List[Tuple[Environment, List[OAStopLink]]],
                        yearly_urban_rides: float, yearly_rural_rides: float) -> List[Tuple[int, float]]:
    """Computes the demand of each stop, based off the proportion of trips from that output area towards the target operator, and the rurality of the region."""

    # Compute the target operator's proportion of trips for each output area, and store it in a dictionary.
    oa_proportions = {}
    for record in target_oa_to_stop:
        if record.output_area not in oa_proportions:
            oa_proportions[record.output_area] = find_target_trip_proportion(target_environment, target_oa_to_stop,
                                                                             record.output_area, others)
    # From this, we can compute the demand from each stop
    stop_demand = {}
    for record in target_oa_to_stop:
        if target_environment.stops[record.stop_id].is_depot:
            continue

        stop_demand.setdefault(record.stop_id, 0.0)

        # Get dictionary entries
        population = record.population
        proportion = oa_proportions.get(record.output_area, 0.0)
        rurality = record.urban_rural == "Rural"

        # Calculate the demand based off all multipliers obtained above.
        stop_demand[record.stop_id] += (population
            * proportion
            * ((yearly_rural_rides if rurality else yearly_urban_rides) / 365.0)
            / 2)  # Divide by 2 to account for return trips

    stop_demand = share_between_close_stops(target_environment, stop_demand)

    return [(stop_id, demand) for stop_id, demand in stop_demand.items()]

def share_between_close_stops(env: Environment, stop_demand: dict, radius_metres: float = 50.0) -> dict:
    """Share each stop's demand between the stops within radius_metres of it, by number of timed trips."""
    stops = [stop for stop in env.stops.values() if not stop.is_depot]

    # Stop positions in metres
    to_national_grid = Transformer.from_crs("EPSG:4326", "EPSG:27700", always_xy=True)
    positions = [to_national_grid.transform(stop.longitude, stop.latitude) for stop in stops]
    tree = KDTree(positions)

    # Number of timed trips calling at each stop (a loop trip counts once)
    trip_counts = {stop.id: 0 for stop in stops}
    for trip in env.trips.values():
        for stop_id in {cp.stop.id for cp in trip.calling_points}:
            if stop_id in trip_counts:
                trip_counts[stop_id] += 1

    shared = {stop.id: 0.0 for stop in stops}  # A new dictionary, so nothing is shared twice
    for stop, position in zip(stops, positions):
        demand = stop_demand.get(stop.id, 0.0)
        if demand == 0:
            continue

        group = [stops[i].id for i in tree.query_ball_point(position, radius_metres)]  # Includes the stop itself
        total_trips = sum(trip_counts[stop_id] for stop_id in group)
        if total_trips == 0:
            shared[stop.id] += demand  # Nothing to share by, so leave it where it is
            continue

        for stop_id in group:
            shared[stop_id] += demand * trip_counts[stop_id] / total_trips

    return shared

def adbas_to_stop_demand(adbas_contents: bytes, oa_adbas_contents: str, others_contents: List[Tuple[bytes, str]], output_directory: str, env_config: dict,
                         demand_config: dict) -> None:
    """
    Create a .adbas-stop-demand.csv file in output_directory for a target environment, from the contents of its .adbas
    cache and .oa-adbas.csv file. others_contents holds the contents of a .adbas cache and its
    .oa-adbas.csv file for each other environment.
    env_config is the "environment" section of config.yaml, and must match the operator and date of the target cache.
    The operator and date of each other cache are read from the cache itself.
    demand_config is the "demand" section of config.yaml.
    """

    others = [(_load_environment(other_adbas, _env_config_of(other_adbas, env_config)), _parse_links(other_oa_adbas))
              for other_adbas, other_oa_adbas in others_contents]

    stop_demand = compute_stop_demand(_load_environment(adbas_contents, env_config), _parse_links(oa_adbas_contents),
                                      others,
                                      demand_config["yearly_urban_rides"], demand_config["yearly_rural_rides"])

    name = env_config["national_operator_code"] + "_" + datetime.date(**env_config["date"]).strftime("%Y%m%d")
    output_file_path = os.path.join(output_directory, f"{name}.adbas-stop-demand.csv")
    with open(output_file_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["stop_id", "demand"])
        writer.writerows(stop_demand)
    print(f"Saved {output_file_path}")
