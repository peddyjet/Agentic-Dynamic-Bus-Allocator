import csv
import datetime
import io
import os
import re
from tracemalloc import stop
from typing import List, NamedTuple, Tuple
from urllib.parse import parse_qs, urlsplit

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
                        target_stop_to_oa: List[OAStopLink],
                        others: List[Tuple[Environment, List[OAStopLink]]],
                        yearly_urban_rides: float, yearly_rural_rides: float) -> List[Tuple[int, float]]:
    """Computes the demand of each stop, based off the proportion of trips from that output area towards the target operator, and the rurality of the region."""

    # Compute the target operator's proportion of trips for each output area, and store it in a dictionary.
    oa_proportions = {}
    for record in target_oa_to_stop:
        if record.output_area not in oa_proportions:
            oa_proportions[record.output_area] = find_target_trip_proportion(target_environment, target_oa_to_stop,
                                                                             record.output_area, others)

    # Next, find the rurality of each stop in a dictionary
    stop_rurality = {}
    for record in target_stop_to_oa:
        if record.stop_id not in stop_rurality:
            stop_rurality[record.stop_id] = record.urban_rural == "Rural"

    # Next, compute the population around each stop, and store it in a dictionary.
    stop_population = {}
    for record in target_stop_to_oa:
        for record2 in target_oa_to_stop:
            if record2.stop_id == record.stop_id:
                if record.stop_id not in stop_population:
                    stop_population[record.stop_id] = 0
                stop_population[record.stop_id] += record2.population

    # From this, we can compute the demand from each stop
    stop_demand = {}
    for record in target_stop_to_oa:
        # Get dictionary entries
        population = stop_population.get(record.stop_id, 0)
        proportion = oa_proportions[record.output_area]
        rurality = stop_rurality[record.stop_id]

        # Calculate the demand based off all multipliers obtained above.
        if rurality:
            stop_demand[record.stop_id] = population * proportion * (yearly_rural_rides / 365.0)
        else:
            stop_demand[record.stop_id] = population * proportion * (yearly_urban_rides / 365.0)

    return [(stop_id, demand) for stop_id, demand in stop_demand.items()]

def adbas_to_stop_demand(adbas_contents: bytes, oa_adbas_contents: str, adbas_oa_contents: str,
                         others_contents: List[Tuple[bytes, str]], output_directory: str, env_config: dict,
                         demand_config: dict) -> None:
    """
    Create a .adbas-stop-demand.csv file in output_directory for a target environment, from the contents of its .adbas
    cache, .oa-adbas.csv file and .adbas-oa.csv file. others_contents holds the contents of a .adbas cache and its
    .oa-adbas.csv file for each other environment.
    env_config is the "environment" section of config.yaml, and must match the operator and date of the target cache.
    The operator and date of each other cache are read from the cache itself.
    demand_config is the "demand" section of config.yaml.
    """

    others = [(_load_environment(other_adbas, _env_config_of(other_adbas, env_config)), _parse_links(other_oa_adbas))
              for other_adbas, other_oa_adbas in others_contents]

    stop_demand = compute_stop_demand(_load_environment(adbas_contents, env_config), _parse_links(oa_adbas_contents),
                                      _parse_links(adbas_oa_contents), others,
                                      demand_config["yearly_urban_rides"], demand_config["yearly_rural_rides"])

    name = env_config["national_operator_code"] + "_" + datetime.date(**env_config["date"]).strftime("%Y%m%d")
    output_file_path = os.path.join(output_directory, f"{name}.adbas-stop-demand.csv")
    with open(output_file_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["stop_id", "demand"])
        writer.writerows(stop_demand)
    print(f"Saved {output_file_path}")
