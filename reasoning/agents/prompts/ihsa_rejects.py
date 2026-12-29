from enum import Enum

class IHSAReject(Enum):
    BusDoesntExist = "REJECT: Bus {bus_id} does not exist. Please reallocate."
    BusHasPassengers = ("REJECT: Regards Trip {trip_id}. Bus {bus_id} has passengers on board, so it cannot be removed from trip {trip_id}. "
                        "Call allocate_bus to send another bus, and leave this bus on the trip. "
                        "If nobody can safely stay on board, call withdraw_bus with emergency set to true instead.")
    TripDoesntExist = "REJECT: Regards Trip {trip_id}. Trip {trip_id} does not exist. Please reallocate."
    TripCancelled = "REJECT: Regards Trip {trip_id}. Trip {trip_id} has been cancelled, so no buses can be allocated to it."
    BusNotOnTrip = "REJECT: Bus {bus_id} is not assigned to trip {trip_id}."

    def __str__(self):
        return self.value