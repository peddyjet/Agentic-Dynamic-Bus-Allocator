import numpy as np

from reasoning.environment.Environment import Environment

PEAK_MULTIPLIERS = {
        6: 1.25, 7: 3.0, 8: 3.5, 9: 2.0,
        12: 1.5, 13: 1.5,
        15: 2.5, 16: 3.5, 17: 2.5, 18: 2.5,
        19: 1.5, 20: 1.0, 21: 0.75, 22: 0.5, 23: 1.25,
}

def generate_demand(environment: Environment, seed: int):
    for trip in environment.trips.values():
        for index, cp in enumerate(trip.calling_points):
            stop = environment.stops[cp.stop.id]
            last = index == len(trip.calling_points) - 1  # nobody boards at the end
            cp.expected_passengers = 0.0 if last else (
                6.0 * 0.3 * stop.density * PEAK_MULTIPLIERS.get(cp.timestamp.hour, 1.0)) # TODO: replace magic numbers with config file
            rng = np.random.default_rng([seed, trip.id, index])
            cp.drawn_passengers = int(rng.poisson(cp.expected_passengers))
            cp.released = False
            cp.served = False
            cp.waiting_passengers = 0.0
