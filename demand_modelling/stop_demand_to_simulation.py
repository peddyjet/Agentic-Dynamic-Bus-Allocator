import csv
import datetime
import os
from collections import Counter, defaultdict
from itertools import zip_longest
from typing import Callable, Dict, List, Tuple

import numpy as np
from haversine import Unit, haversine
from pydantic import BaseModel
from pyproj import Transformer
from scipy.interpolate import PchipInterpolator
from scipy.spatial import KDTree

from demand_modelling.adbas_to_stop_demand import _load_environment
from reasoning.environment.Environment import Environment

FLOW_MINUTES = 20  # How long before departure passengers arrive at a stop


class PassengerFlow(BaseModel):
    time: datetime.datetime
    intake: int  # Passengers getting on


class SimulationCallingPoint(BaseModel):
    stop_id: int
    passenger_flow: List[PassengerFlow]
    outtake: int  # Passengers getting off

class ProcessedCallingPoint(SimulationCallingPoint):
    timestamp: datetime.datetime
    trip_id: int
    avg_demand : float

SimulationTrip = List[SimulationCallingPoint]


class Simulation(BaseModel):
    """The contents of a .adbas-simulation.json file."""
    date: datetime.datetime
    operator: str
    trips: List[SimulationTrip]


def _parse_stop_demand(csv_contents: str) -> Dict[int, float]:
    """Convert the contents of a .adbas-stop-demand.csv file into a dictionary of stop ID to daily demand."""
    rows = [row for row in csv.reader(csv_contents.splitlines()) if row]  # Ignore blank lines
    return {int(row[0]): float(row[1]) for row in rows[1:]}  # Skip the header row


def _parse_stop_rurality(csv_contents: str) -> Dict[int, str]:
    """Convert the contents of a .adbas-oa.csv file into a dictionary of stop ID to "urban" or "rural"."""
    return {int(row["stop_id"]): row["URB_RUR"].lower() for row in csv.DictReader(csv_contents.splitlines())}


def make_flow_curve(hourly_flow: Dict[int, float]) -> Callable[[datetime.datetime], float]:
    """
    Turn the hourly percentages into a smooth curve, which gives the flow at any time in percent per hour.

    The running total through the day is interpolated, and the flow is its slope. Each hour therefore still adds up to
    its own percentage, and the flow is never negative.
    """
    # Three days in a row, so that the curve carries smoothly over midnight
    percentages = [hourly_flow[hour] for hour in range(24)] * 3
    running_total = np.concatenate([[0.0], np.cumsum(percentages)])
    slope = PchipInterpolator(np.arange(-24, 49), running_total).derivative()

    def flow_at(time: datetime.datetime) -> float:
        return float(slope(time.hour + time.minute / 60 + time.second / 3600))

    return flow_at


def _alighting_counts(ridden_miles: np.ndarray, bands: List[dict], boarded: int,
                      rng: np.random.Generator) -> List[int]:
    """
    Draw how many of the passengers who boarded together get off at each later calling point.

    ridden_miles is the distance to each later calling point. Each distance band's share is divided between the calling
    points within it. A band with no calling points is left out, so that everyone who boarded gets off.
    """
    if len(ridden_miles) == 0:
        return []
    furthest = max(bands, key=lambda band: band["max_miles"])  # Also takes anything beyond every band
    stop_bands = [next((i for i, band in enumerate(bands) if miles < band["max_miles"]), bands.index(furthest))
                  for miles in ridden_miles]
    stops_in_band = np.bincount(stop_bands, minlength=len(bands))
    weights = np.array([bands[i]["share"] / stops_in_band[i] for i in stop_bands])
    return [int(count) for count in rng.multinomial(boarded, weights / weights.sum())]


def _special_journeys(stop_count: int, total: int, rng: np.random.Generator) -> Tuple[List[int], List[int]]:
    """
    Draw how many get on and off at each calling point on the outward trip of a school, contract or other special
    service. Pick ups are even. 80% ride to the final calling point, and the rest get off evenly at the stops on the way.
    Reversing the result, and swapping on with off, gives the return trip.
    """
    on, off = [0] * stop_count, [0] * stop_count
    if stop_count < 2:
        return on, off

    for stop, boarded in enumerate(rng.multinomial(total, np.full(stop_count - 1, 1 / (stop_count - 1)))):
        between = stop_count - stop - 2  # Calling points after this one, before the final one
        to_end = int(rng.binomial(boarded, 0.8)) if between else int(boarded)
        on[stop] = int(boarded)
        off[-1] += to_end
        if between:
            for offset, count in enumerate(rng.multinomial(boarded - to_end, np.full(between, 1 / between))):
                off[stop + 1 + offset] += int(count)
    return on, off

def _add_return_rides(environment: Environment, rides: List[Tuple[int, int, int]],
                      processed: List[ProcessedCallingPoint], flow_at: Callable[[datetime.datetime], float],
                      rng: np.random.Generator, radius_metres: float = 100.0) -> None:
    """Send each passenger home on a later standard trip, from beside where they got off to beside where they got on."""
    stops = list(environment.stops.values())
    to_national_grid = Transformer.from_crs("EPSG:4326", "EPSG:27700", always_xy=True)
    positions = [to_national_grid.transform(stop.longitude, stop.latitude) for stop in stops]
    nearby = {stop.id: {stops[i].id for i in found}
              for stop, found in zip(stops, KDTree(positions).query_ball_point(positions, radius_metres))}

    trips = environment.trips
    calls = {}  # Stop ID to the (trip ID, index) of each standard call there
    points = {}  # (Trip ID, index) to its processed calling point
    counts = Counter()
    for point in processed:
        key = (point.trip_id, counts[point.trip_id])
        counts[point.trip_id] += 1
        points[key] = point
        if len(trips[point.trip_id].service.trips) != 2:
            calls.setdefault(point.stop_id, []).append(key)

    one_way, options_for = 0, {}
    for trip_id, on, off in rides:
        if (trip_id, on, off) not in options_for:
            outward = trips[trip_id].calling_points
            options = []
            for stop_id in nearby[outward[off].stop.id]:
                for other, index in calls.get(stop_id, []):
                    if points[other, index].timestamp <= outward[off].timestamp:
                        continue
                    end = next((i for i in range(index + 1, len(trips[other].calling_points))
                                if trips[other].calling_points[i].stop.id in nearby[outward[on].stop.id]), None)
                    if end is not None:
                        options.append((other, index, end))
            weights = np.array([flow_at(points[other, index].timestamp) for other, index, _ in options])
            options_for[trip_id, on, off] = options, weights / weights.sum() if options else None
        options, chances = options_for[trip_id, on, off]
        if not options:
            one_way += 1
            continue
        other, index, end = options[rng.choice(len(options), p=chances)]
        points[other, index].passenger_flow[rng.integers(FLOW_MINUTES)].intake += 1
        points[other, end].outtake += 1
    print(f"{one_way} of {len(rides)} passengers have no later bus home")

def _build_trips(environment: Environment, stop_demand: Dict[int, float], day_multiplier: float,
                 flow_at: Callable[[datetime.datetime], float], stop_rurality: Dict[int, str], trip_distance: dict,
                 seed: int) -> List[SimulationTrip]:
    """
    Compute the passengers getting on and off at each calling point of each trip, in the FLOW_MINUTES before departure.

    environment      The target environment. Departure times are environment.trips[...].calling_points[...].timestamp
    stop_demand      Stop ID to daily demand. The depot, and any stop without an Output Area, has no entry
    day_multiplier   The multiplier for the day of the week of the environment's date
    flow_at          The percentage (0-100) of a day's trips starting per hour at a given time (see make_flow_curve)
    stop_rurality    Stop ID to "urban" or "rural". A stop without an Output Area has no entry
    trip_distance    For "urban" and "rural", the average_miles of a trip, and the share (%) of trips in each distance band
    seed             The passenger generation seed
    """
    rng = np.random.default_rng(seed)

    processed_calling_points : List[ProcessedCallingPoint] = []
    special_totals = {}  # Service ID to the passengers on each of its two trips

    # How many standard trips leave each stop in each hour, so that the passengers waiting then are shared between them
    departures = Counter((point.stop.id, point.timestamp.hour)
                         for trip in environment.trips.values() if len(trip.service.trips) != 2
                         for point in trip.calling_points[:-1])

    # The part of the day's flow which each stop has buses for
    flow_totals = defaultdict(float)
    for trip in environment.trips.values():
        if len(trip.service.trips) != 2:
            for point in trip.calling_points[:-1]:
                flow_totals[point.stop.id] += flow_at(point.timestamp) / departures[point.stop.id, point.timestamp.hour]

    # How many standard and two-trip calls share each stop's demand
    standard_calls, special_calls = Counter(), Counter()
    for trip in environment.trips.values():
        special = len(trip.service.trips) == 2
        if special and trip.id != min(trip.service.trips, key=lambda t: t.start_time(as_date=True)).id:
            continue  # Only the outward trip takes demand from its stops
        for point in trip.calling_points[:-1]:
            (special_calls if special else standard_calls)[point.stop.id] += 1
    call_share = {stop: 1 / (standard_calls[stop] + special_calls[stop]) for stop in standard_calls | special_calls}

    rides = [] # Trip ID, Index of Calling Points of where each passenger got on and off, for later return trips

    # Main Loop: for each trip, for each calling point, draw how many passengers get on and off, and when they arrive at the stop
    for trip in environment.trips.values():
        outtake_stack = [0] # Each calling point takes the top of the stack and keeps it as their outtake. The rest of the stack is passed down to the next calling point.
        distance_stack = [] # Each calling point, in order of the trip, and its distance from the one behind it. The first calling point is 0.

        on, off = [], []  # Boardings and alightings at each calling point, for two-trip services

        # Compute the distance stack
        previous_stops = [cp.stop for cp in trip.calling_points[:1] + trip.calling_points[:-1]]  # The first is its own
        for previous, cp in zip(previous_stops, trip.calling_points):
            distance_stack.append(haversine((previous.latitude, previous.longitude),
                                            (cp.stop.latitude, cp.stop.longitude),
                                            unit=Unit.MILES))  # In a straight line

        for index, cp in enumerate(trip.calling_points):

            processed = ProcessedCallingPoint(timestamp=cp.timestamp, trip_id=trip.id,
                stop_id=cp.stop.id, avg_demand=stop_demand.get(cp.stop.id, 0.0), passenger_flow=[],
                outtake=0)

            if len(trip.service.trips) == 2:
                # If there are only 2 trips a day, that means the service is likely a school, contract or other special service.
                # Consequently, we assume that 80% of passengers will alight at the final calling point, and only 20% at all others.
                # On the return trip, the same applies, but in reverse. 80% of passengers will board at the first calling point, and only 20% at all others.
                # Pick ups will be even on the first trip, and drop offs will be even on the second trip.
                first, second = sorted(trip.service.trips, key=lambda t: t.start_time(as_date=True))

                # The same passengers travel out and back, so the total is drawn once for both trips
                if trip.service.id not in special_totals:
                    demand = sum(stop_demand.get(point.stop.id, 0.0) * call_share[point.stop.id]
                                 for point in first.calling_points[:-1])
                    special_totals[trip.service.id] = int(rng.poisson(demand * day_multiplier))

                if index == 0:
                    on, off = _special_journeys(len(trip.calling_points), special_totals[trip.service.id], rng)
                    if trip.id == second.id:  # The return is the outward journey in reverse
                        on, off = off[::-1], on[::-1]

                minute_bins = rng.multinomial(on[index], rng.dirichlet(np.ones(FLOW_MINUTES)))
                processed.passenger_flow = [
                    PassengerFlow(time=cp.timestamp - datetime.timedelta(minutes=FLOW_MINUTES - minute),
                                  intake=int(count))
                    for minute, count in enumerate(minute_bins)]
                processed.outtake = off[index]

            else:
                # If there are more than 2 trips a day, that means the service is likely a standard one.
                # Consequently, we can distribute the passengers relative to the time of day as normal.

                if index == len(trip.calling_points) - 1 or flow_totals[cp.stop.id] == 0:
                    expected = 0  # Nobody boards at the end, or there is no flow at this stop's bus times
                else:
                    share = (flow_at(cp.timestamp) / departures[cp.stop.id, cp.timestamp.hour]
                             / flow_totals[cp.stop.id])
                    standard_part = standard_calls[cp.stop.id] * call_share[cp.stop.id]
                    expected = share * standard_part * day_multiplier * processed.avg_demand

                # Draw a whole number of passengers first, then share them between the minutes
                minute_bins = rng.multinomial(rng.poisson(expected), rng.dirichlet(np.ones(FLOW_MINUTES)))
                passenger_arrival_bins = [
                    PassengerFlow(time=cp.timestamp - datetime.timedelta(minutes=FLOW_MINUTES - minute),
                                  intake=int(count))
                    for minute, count in enumerate(minute_bins)]
                processed.passenger_flow = passenger_arrival_bins

                processed.outtake = outtake_stack.pop(0)

                # Those who boarded here get off at later calling points, depending on how far they ride
                boarded = sum(flow.intake for flow in passenger_arrival_bins)
                ridden_miles = np.cumsum(distance_stack[index + 1:])  # From this calling point to each later one
                bands = trip_distance[stop_rurality.get(cp.stop.id, "rural")]["bands"]
                personal_stack = _alighting_counts(ridden_miles, bands, boarded, rng)

                # Document the rides for later return trips
                rides += [(trip.id, index, index + 1 + offset)
                            for offset, count in enumerate(personal_stack) for _ in range(count)]

                # Add them stop by stop: the first entry of each list is the next calling point
                outtake_stack = [waiting + added for waiting, added
                                 in zip_longest(outtake_stack, personal_stack, fillvalue=0)]

            processed_calling_points.append(processed)

    _add_return_rides(environment, rides, processed_calling_points, flow_at, rng)

    trip_groups = {}
    for cp in processed_calling_points:
        if cp.trip_id not in trip_groups:
            trip_groups[cp.trip_id] = []
        trip_groups[cp.trip_id].append(SimulationCallingPoint(stop_id=cp.stop_id, passenger_flow=cp.passenger_flow, outtake=cp.outtake))

    return list(trip_groups.values())

def stop_demand_to_simulation(adbas_contents: bytes, stop_demand_contents: str, adbas_oa_contents: str,
                              output_directory: str, env_config: dict, demand_config: dict,
                              passenger_flow: List[dict], trip_distance: dict, seed: int) -> None:
    """
    Create a .adbas-simulation.json file in output_directory for a target environment, from the contents of its .adbas
    cache, .adbas-stop-demand.csv file and .adbas-oa.csv file.
    env_config is the "environment" section of config.yaml, and must match the operator and date of the cache.
    demand_config, passenger_flow and trip_distance are the "demand", "passenger_flow" and "trip_distance" sections of
    config.yaml.
    """
    date = datetime.datetime(**env_config["date"])
    day_multiplier = demand_config[f"{date.strftime('%A').lower()}_multiplier"]
    hourly_flow = {entry["hour"]: entry["average"] for entry in passenger_flow}

    environment = _load_environment(adbas_contents, env_config)
    stop_demand = _parse_stop_demand(stop_demand_contents)
    stop_rurality = _parse_stop_rurality(adbas_oa_contents)

    simulation = Simulation(
        date=date, operator=env_config["national_operator_code"],
        trips=_build_trips(environment, stop_demand, day_multiplier, make_flow_curve(hourly_flow),
                           stop_rurality, trip_distance, seed))

    name = env_config["national_operator_code"] + "_" + date.strftime("%Y%m%d")
    output_file_path = os.path.join(output_directory, f"{name}.adbas-simulation.json")
    with open(output_file_path, "w", encoding="utf-8") as f:
        f.write(simulation.model_dump_json(indent=2))
    print(f"Saved {output_file_path}")
