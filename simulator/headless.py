import argparse
import hashlib
import json
import os
import subprocess
import threading
from datetime import datetime, time, timedelta
from typing import Any, Callable, override

from camel.models import BaseModelBackend

from events.event_bus import default_bus
from events.EventNames import EventNames
from profiling.PerformanceProfiler import PerformanceProfiler
from reasoning.agent_interface.BusAllocatorProtocol import BusAllocatorProtocol
from reasoning.environment.Environment import Environment
from reasoning.models.bus import Bus
from reasoning.models.timetabling import Trip
from simulator.SimulationManager import SimulationManager

STEP_SECONDS = 60  # The same as the simulator window
LATEST_END = timedelta(hours=48)  # Give up if buses are still running this long after midnight


class TokenCounter:
    """Add up the tokens used by every request to the model."""

    def __init__(self, model: BaseModelBackend):
        self.totals: dict[str, int] = {"requests": 0, "input_new": 0, "input_cached": 0, "output": 0}
        self._lock: threading.Lock = threading.Lock()  # Several agents can finish at the same time
        self.on_reply: Callable[[Any, Any], None] | None = None  # Given what was sent and what came back
        original_run = model.run

        def counted_run(*args: Any, **kwargs: Any) -> Any:
            response: Any = original_run(*args, **kwargs)
            self._add(getattr(response, "usage", None))
            if self.on_reply is not None:
                self.on_reply(args[0], response)
            return response

        setattr(model, "run", counted_run)

    def _add(self, usage: Any):
        with self._lock:
            self.totals["requests"] += 1
            if usage is None:
                return
            cached: int = getattr(usage, "prompt_cache_hit_tokens", None) or 0
            self.totals["input_new"] += usage.prompt_tokens - cached
            self.totals["input_cached"] += cached
            self.totals["output"] += usage.completion_tokens



class RecordingSimulationManager(SimulationManager):
    """The usual simulation, which also notes down which buses served each trip."""

    def __init__(self, environment: Environment, cai: BusAllocatorProtocol, seed: int):
        super().__init__(environment, cai, STEP_SECONDS, seed=seed)
        self.buses_used: dict[int, dict[int, dict[str, Any]]] = {}  # Trip ID, then bus ID

    @override
    def _handle_stop_arrival(self, bus: Bus, calling_point: Trip.CallingPoint, trip: Trip):
        # Handle buses arriving at bus stops as they always have
        super()._handle_stop_arrival(bus, calling_point, trip)

        # Record all the information about what happened following the stop arrival being handled, for logging purposes
        record = self.buses_used.setdefault(trip.id, {}).setdefault(
            bus.id, {"reg_plate": bus.reg_plate, "capacity": bus.capacity, "max_on_board": 0, "max_delay_seconds": 0})
        record["max_on_board"] = max(record["max_on_board"], round(bus.current_passengers))
        record["max_delay_seconds"] = max(record["max_delay_seconds"], round(bus.delay_seconds))



def summarise_trip(trip: Trip, buses: list[dict[str, Any]], cancelled: bool) -> dict[str, Any]:
    """
    After a trip is completed, return a summary of every that happened.
    """
    turned_up = left_behind = no_bus = calls_served = 0
    for cp in trip.calling_points:
        arrived = sum(count for _, count in cp.arrivals[:cp.arrived])
        turned_up += arrived
        if cp.served:
            calls_served += 1
            left_behind += round(cp.waiting_passengers)  # A bus called, but did not take them
        else:
            no_bus += round(cp.waiting_passengers)  # No bus has got here
    return {
        "trip_id": trip.id,
        "route": trip.service.route_name,
        "start": trip.calling_points[0].timestamp.isoformat(),
        "cancelled": cancelled,
        "calls": len(trip.calling_points),
        "calls_served": calls_served,
        "turned_up": turned_up,
        "boarded": turned_up - left_behind - no_bus,
        "left_behind": left_behind,
        "no_bus": no_bus,
        "set_down": sum(cp.set_down for cp in trip.calling_points),
        "buses": buses,
    }


def code_version() -> str:
    """The git commit this run used, ending in -dirty if files have been changed since."""
    try:
        return subprocess.check_output(["git", "describe", "--always", "--dirty"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


async def run_headless(args: argparse.Namespace, config: dict[str, Any], model: BaseModelBackend,
                       cai: BusAllocatorProtocol, environment: Environment, profiler: PerformanceProfiler):
    """
    Run the simulation in headless mode; the main endpoint for headless simulation.
    """

    # Resolve the output file, and check that the cache is valid for headless simulation
    out: str | None = args.out
    if out is None:
        raise SystemExit("Headless runs need --out results.json")
    if not environment.pre_compute_demand:
        raise SystemExit("Headless runs need a .adbas2 file given with --cache")
    if os.path.exists(out):
        raise SystemExit(f"{out} already exists. Choose another name, so that no results are lost.")
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)

    # Calculate the time of midnight
    midnight = datetime.combine(environment.current_time.date(), time(), environment.current_time.tzinfo)

    # From midnight, determine the hard simulation cutoff
    stop_at: datetime | None = None if args.stop_at is None else midnight + args.stop_at

    # Sort the log messages by time, and check that they are all before the hard cutoff
    messages: list[tuple[datetime, str]] = sorted((midnight + when, text) for when, text in args.log or [])
    if stop_at is not None and messages and messages[-1][0] >= stop_at:
        raise SystemExit("Every --log time has to be before --stop-at")

    # Determine the random seed to use, and create the token counter for the model
    seed: int = args.seed if args.seed is not None else int(config["simulation"]["default_seed"])
    tokens = TokenCounter(model)
    cancelled: set[int] = set()
    failures: list[str] = []
    agent_log: list[dict[str, str]] = []
    steps: list[dict[str, Any]] = []
    started = datetime.now()

    # Open the log and call files.
    name = os.path.splitext(out)[0]
    with open(name + ".log", "w", encoding="utf-8") as log_file, \
            open(name + ".calls.jsonl", "w", encoding="utf-8") as calls_file:
        calls_lock = threading.Lock()

        def record_call(sent: Any, response: Any):
            """
            Record the call to the model, for insertion into the calls file.
            """
            call = {"time": environment.current_time.isoformat(), "sent": sent, "reply": response.model_dump()}
            with calls_lock:
                _ = calls_file.write(json.dumps(call, default=str) + "\n")
                calls_file.flush()

        # Record a call every time a model replies.
        tokens.on_reply = record_call

        def record(source: str, message: str):
            """
            Record a log message from an agent, for insertion into the log file.
            """
            line = f"{environment.current_time:%H:%M} [{source}] {message}"
            _ = log_file.write(line + "\n")
            log_file.flush()
            agent_log.append({"time": environment.current_time.isoformat(), "agent": source, "message": message})
            if message.startswith("Agent error, giving up"):  # An agent failed every attempt, usually because of the API
                failures.append(line)
                print(line)

        def note_cancelled(trip_id: int):
            """Logs a cancelled trip, so that it can be reported in the results."""
            cancelled.add(trip_id)

        def note_step(agent: str, duration_ms: float):
            """Records how long a step took, so that it can be reported in the results."""
            steps.append({"agent": agent, "seconds": round(duration_ms / 1000, 3),
                          "simulated_time": environment.current_time.isoformat()})

        # Subscribe to the event bus, so that every log message, trip cancellation and step is recorded
        default_bus.subscribe(EventNames.STEP_COMPLETE, note_step)
        default_bus.subscribe(EventNames.LOG_MESSAGE, record)
        default_bus.subscribe(EventNames.TRIP_CANCELLED, note_cancelled)
        simulation = RecordingSimulationManager(environment, cai, seed)

        async def let_agents_finish():
            await cai.wait_for_agents()
            # Makes the simulation check again whether any agent is busy, so that it cannot stay paused by mistake
            default_bus.emit(EventNames.AGENT_BUSY, agent="headless", queue_depth=0)

        # Run the simulation, until either the day is finished or the hard cutoff is reached
        last_end = max(trip.calling_points[-1].timestamp for trip in environment.trips.values())
        finished = False
        hour = -1
        while True:
            now = environment.current_time

            # Handle any log messages that are due to be printed at this time
            while messages and now >= messages[0][0]:
                _, text = messages.pop(0)
                record("YOU", text)
                cai.send_log(text)
                await let_agents_finish()

            # Stop if the day is finished, or if the hard cutoff has been reached
            if now > last_end and not any(bus.current_trip_id_queue for bus in environment.buses.values()):
                finished = True
                break
            if stop_at is not None and now >= stop_at:
                finished = True
                break
            if now >= midnight + LATEST_END:
                break

            # Print the simulated time every hour, and tick the simulation forward by one step
            if now.hour != hour:
                hour = now.hour
                print(f"Simulated time {now:%d %b %H:%M}")
            simulation.tick()
            await let_agents_finish()

    # Summarise the results of the simulation
    trips = [summarise_trip(trip, list(simulation.buses_used.get(trip.id, {}).values()), trip.id in cancelled)
             for trip in environment.trips.values()]
    delays = profiler.get_delay_stats()
    results: dict[str, Any] = {
        "settings": {
            "file": os.path.basename(args.cache),
            "file_sha256": hashlib.sha256(open(args.cache, "rb").read()).hexdigest(),
            "typical": args.typical,
            "allocator": args.allocator,
            "model": config["model"],
            "seed": seed,
            "step_seconds": STEP_SECONDS,
            "stop_at": None if stop_at is None else stop_at.isoformat(),
            "messages": [[(midnight + when).isoformat(), text] for when, text in args.log or []],
            "code_version": code_version(),
        },
        "run": {
            "finished": finished,
            "agent_failures": len(failures),
            "simulated_end": environment.current_time.isoformat(),
            "real_seconds": round((datetime.now() - started).total_seconds()),
            "tokens": tokens.totals,
        },
        "totals": {
            **{key: sum(trip[key] for trip in trips) for key in ("turned_up", "boarded", "left_behind", "no_bus", "set_down")},
            "trips_cancelled": len(cancelled),
            "trips_without_a_bus": sum(1 for trip in trips if not trip["buses"]),
            "interlines": profiler.get_interline_count(),
            "mean_delay_seconds": round(delays.mean, 1),
            "max_delay_seconds": round(delays.max, 1),
            "delay_sum_seconds": profiler.get_delay_sum(),
            "delays_recorded": delays.count,
        },
        "incidents": [incident.model_dump() for incident in cai.get_incident_store().get_incidents()],
        "agent_log": agent_log,
        "steps": steps,
        "trips": trips,
    }

    # Save the results to the output file, and print a summary of the totals
    with open(out, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    # Debrief the user on the results of the simulation, and whether it was successful
    print(f"Saved {out}")
    print("Totals:", results["totals"])
    if args.allocator == "agentic":
        print("Tokens:", tokens.totals)
    if failures or not finished:
        raise SystemExit("WARNING: do not use these results. "
                         + (f"{len(failures)} agent step(s) failed." if failures else "The day did not finish."))
