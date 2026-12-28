import glob
import json
import os
import zipfile
from datetime import datetime

from reasoning.environment.Environment import Environment


def read_adbas2(path: str) -> tuple[bytes, dict]:
    """The .adbas cache and the simulation data inside a .adbas2 file."""
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        adbas = archive.read(next(n for n in names if n.endswith('.adbas')))
        simulation = json.loads(archive.read(next(n for n in names if n.endswith('.adbas-simulation.json'))))
    return adbas, simulation


def attach_recorded_passengers(environment: Environment, simulation: dict):
    """Give each calling point its recorded arrivals and set-downs, checking that the trips line up."""
    trips = list(environment.trips.values())
    if len(trips) != len(simulation['trips']):
        raise ValueError(f"The file has {len(simulation['trips'])} trips, but the cache has {len(trips)}.")

    for trip, recorded in zip(trips, simulation['trips']):
        if [cp.stop.id for cp in trip.calling_points] != [point['stop_id'] for point in recorded]:
            raise ValueError(f'The stops of trip {trip.id} do not match the file.')

        on_board = 0
        for cp, point in zip(trip.calling_points, recorded):
            cp.arrivals = [(datetime.fromisoformat(flow['time']), flow['intake'])
                           for flow in point['passenger_flow'] if flow['intake']]
            cp.drawn_passengers = sum(count for _, count in cp.arrivals)
            cp.expected_passengers = float(cp.drawn_passengers)
            cp.outtake = point['outtake']
            cp.planned_on_board = on_board  # How many the file has on board as the bus arrives
            on_board += cp.drawn_passengers - cp.outtake

    environment.pre_compute_demand = True


def use_typical_passengers(environment: Environment, folder: str, current: str):
    """Make the expected numbers the average over the other .adbas2 files in folder."""
    paths = [path for path in sorted(glob.glob(os.path.join(folder, '*.adbas2')))
             if not os.path.samefile(path, current)]
    if not paths:
        raise ValueError(f'There are no other .adbas2 files in {folder}.')
    trips = list(environment.trips.values())
    totals = [[0] * len(trip.calling_points) for trip in trips]
    for path in paths:
        _, simulation = read_adbas2(path)
        if len(simulation['trips']) != len(trips):
            raise ValueError(f'{path} has a different number of trips.')
        for total, trip, recorded in zip(totals, trips, simulation['trips']):
            if [cp.stop.id for cp in trip.calling_points] != [point['stop_id'] for point in recorded]:
                raise ValueError(f'The stops of trip {trip.id} do not match {path}.')
            for index, point in enumerate(recorded):
                total[index] += sum(flow['intake'] for flow in point['passenger_flow'])

    for total, trip in zip(totals, trips):
        for cp, count in zip(trip.calling_points, total):
            cp.expected_passengers = count / len(paths)
