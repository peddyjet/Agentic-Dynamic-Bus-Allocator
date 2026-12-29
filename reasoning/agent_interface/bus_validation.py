from datetime import timedelta
from reasoning.agents.prompts.asa_rejects import CAPACITY_ERROR_THRESHOLD, ASAReject
from reasoning.agents.tools.distance_calculator import distance_calculator
from reasoning.environment.Environment import Environment
from reasoning.models.timetabling import Trip

# How late an idle bus may reach the start of an upcoming trip and still be allocated to it
LATE_ARRIVAL_GRACE = timedelta(minutes=60)


def is_bus_valid(env : Environment, bus_id : int, trip_id : int):
    """
    Checks whether a bus can be allocated to a trip.
    :returns: (None, None) if it can, otherwise the reject and the conflicting trip ID, if any.
    """
    bus = env.buses.get(bus_id)
    if bus is None:
        return ASAReject.BusDoesntExist, None

    if len(bus.faults) > 0:
        return ASAReject.BusWithdrawn, None

    trip = env.trips.get(trip_id)
    if trip is None:
        raise IndexError("No trips were found. This should not happen.")

    if bus.capacity < trip.average_passenger_loading() * CAPACITY_ERROR_THRESHOLD:
        return ASAReject.BusTooSmall, None

    if len(trip.calling_points) > 0:
        # Runs checks for if a bus is interlining
        for queued_trip_id in bus.current_trip_id_queue or []:
            queued_trip = env.trips.get(queued_trip_id)
            if queued_trip is None:
                continue

            if queued_trip.start_time(True) < trip.end_time(True) and queued_trip.end_time(True) > trip.start_time(True):
                return ASAReject.BusConflict, queued_trip_id

            if not _validate_distance(queued_trip, trip):
                return ASAReject.CannotDeadrun, queued_trip_id

        # Runs checks for if the bus can get from where it is now to what would be its first trip
        is_first_trip = all(
            trip.start_time(True) < env.trips[i].start_time(True)
            for i in bus.current_trip_id_queue or [] if i in env.trips
        )
        if is_first_trip and bus.current_stop_id is not None and env.current_time < trip.start_time(True):
            bus_position = env.stops.get(bus.current_stop_id)
            if bus_position is None:
                raise IndexError("No stops were found. This should not happen.")

            starting_calling_point = trip.calling_points[0]
            if env.current_time + timedelta(seconds=distance_calculator(bus_position, starting_calling_point.stop)) > trip.start_time(True) + LATE_ARRIVAL_GRACE:
                return ASAReject.CannotDeadrunToTrip, None

    return None, None


def _validate_distance(trip_a : Trip, trip_b : Trip):
    """
    Finds if it is viable to deadrun between two trips, based on the travel time between their starts and finishes.
    This is the same travel time agents are given by calculate_distance.
    :param trip_a: The first trip to check
    :param trip_b: The second trip to check
    :return true if it is viable, false otherwise
    """
    sooner = trip_a if trip_a.start_time(True) < trip_b.start_time(True) else trip_b
    later = trip_a if trip_a.end_time(True) > trip_b.end_time(True) else trip_b

    a = sooner.calling_points[-1].stop
    b = later.calling_points[0].stop

    time_diff = later.start_time(True) - sooner.end_time(True)
    return timedelta(seconds=float(distance_calculator(a, b))) <= time_diff
