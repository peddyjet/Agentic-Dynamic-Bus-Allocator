from enum import Enum

CAPACITY_ERROR_THRESHOLD = 0.5

class ASAReject(Enum):
    TripCancelled = "REJECT: Regards Trip {trip_id}. Trip {trip_id} has been cancelled, so no buses can be allocated to it. Please refuse to allocate any buses to this trip."
    BusWithdrawn = "REJECT: Regards Trip {trip_id}. Bus {bus_id} is withdrawn. Your allocation was therefore denied, and no trips were allocated. Please reallocate."
    BusDoesntExist = "REJECT: Regards Trip {trip_id}. Bus {bus_id} does not exist. Your allocation was therefore denied, and no trips were allocated. Please reallocate."
    BusTooSmall = "REJECT: Regards Trip {trip_id}. Bus {bus_id} has too low capacity. Your allocation was therefore denied, and no trips were allocated. Please reallocate."
    BusWontFit = "REJECT: Regards Trip {trip_id}. Bus {bus_id} won't fit in the smaller areas of the route. Your allocation was therefore denied, and no trips were allocated. Please reallocate."
    BusConflict = ("REJECT: Regards Trip {trip_id}. Another ASA allocated Bus {bus_id} at the same time as you, to trip {conflicting_trip_id}. Your allocation was therefore denied, and your trip was not allocated. "
                   "This is not your fault. Please Reallocate.")
    CannotDeadrun = ("REJECT: Regards Trip {trip_id}. Bus {bus_id} cannot deadrun from trip {conflicting_trip_id} to trip {trip_id}, due to the distance between stops."
                     " Your allocation was therefore denied, and no trips were allocated. Please reallocate.")
    CannotDeadrunToTrip = ("REJECT: Regards Trip {trip_id}. Bus {bus_id} cannot deadrun to trip {trip_id}, due to its distance from the trip start location."
                           " Your allocation was therefore denied, and no trips were allocated. Please reallocate.")
    ImproperCancellation = ("REJECT: Regards Trip {trip_id}. You attempted to cancel a trip that has eligible buses available. Your cancellation was therefore denied, and no trips were allocated. Please reallocate. "
                            "If you are cancelling because running the trip would be unsafe or illegal, cancel again with safety_cancel set to true.")
    TripUnderWay = ("REJECT: Regards Trip {trip_id}. Trip {trip_id} is carrying passengers, so it cannot be cancelled. Your cancellation was therefore denied, and no trips were allocated. "
                    "If there is no suitable extra bus, answer with cancel set to false and no buses. "
                    "If running the trip would be unsafe or illegal, cancel again with safety_cancel set to true.")

    def __str__(self):
        return self.value
