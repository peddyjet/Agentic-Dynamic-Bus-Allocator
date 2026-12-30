"""The command-line arguments, and the checks on their values."""
import argparse
import datetime
import os

import yaml

from startup.config import DAYS

MODES = ("run", "cache", "map-oa", "stop-demand", "simulation", "adbas2")


def existing_directory(path: str) -> str:
    if not os.path.isdir(path):
        raise argparse.ArgumentTypeError(f"not an existing directory: {path!r}")
    return path


def existing_file(extension: str | tuple[str, ...]):
    """Build an argparse type which accepts only existing files ending in `extension`."""
    def check(path: str) -> str:
        if not (path.endswith(extension) and os.path.isfile(path)):
            raise argparse.ArgumentTypeError(f"not an existing {extension} file: {path!r}")
        return path
    return check


def cache_file(path: str) -> str:
    """Like the cache prompt, allow a blank value (no cache) and an omitted .adbas extension."""
    if not path:
        return path
    if not path.endswith(('.adbas', '.adbas2')):
        path += '.adbas'
    return existing_file(('.adbas', '.adbas2'))(path)


def iso_date(text: str) -> dict:
    """Parse YYYY-MM-DD into the same shape as the date in config.yaml."""
    try:
        date = datetime.date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a YYYY-MM-DD date: {text!r}")
    return {"year": date.year, "month": date.month, "day": date.day}


def yaml_mapping(text: str) -> dict:
    try:
        value = yaml.safe_load(text)
    except yaml.YAMLError:
        value = None
    if not isinstance(value, dict):
        raise argparse.ArgumentTypeError(f"not a YAML mapping: {text!r}")
    return value


def yaml_passenger_flow(text: str) -> list:
    try:
        value = yaml.safe_load(text)
    except yaml.YAMLError:
        value = None
    if not (isinstance(value, list) and all(isinstance(e, dict) and {"hour", "average"} <= e.keys() for e in value)):
        raise argparse.ArgumentTypeError(f"not a YAML list of hour and average: {text!r}")
    return value


class DepotAction(argparse.Action):
    """Store `--depot LAT LON` in the same shape as the depot in config.yaml."""
    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, {"latitude": values[0], "longitude": values[1]})


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Agentic Dynamic Bus Allocator. Each argument answers one of the program's questions; "
                    "any question left unanswered is asked interactively.")
    parser.add_argument("mode", nargs="?", choices=MODES,
                        help="run the system, only create a .adbas cache, map stops and Output Areas, "
                             "compute the demand at each stop, create the passenger simulation data, "
                             "or bundle a cache and its simulation data into a .adbas2 file")

    _add_run_arguments(parser)
    _add_headless_arguments(parser)
    _add_saving_arguments(parser)
    _add_mapping_arguments(parser)
    _add_demand_arguments(parser)
    _add_simulation_arguments(parser)
    _add_bundle_arguments(parser)
    _add_config_overrides(parser)

    args = parser.parse_args(argv)
    for adbas, oa_adbas in args.other or []:
        for path, extension in ((adbas, ".adbas"), (oa_adbas, ".oa-adbas.csv")):
            try:
                existing_file(extension)(path)
            except argparse.ArgumentTypeError as error:
                parser.error(f"argument --other: {error}")
    return args


def _add_run_arguments(parser: argparse.ArgumentParser):
    run = parser.add_argument_group("run mode")
    cache = run.add_mutually_exclusive_group()
    cache.add_argument("--cache", type=cache_file, metavar="FILE", help=".adbas cache file to load")
    cache.add_argument("--no-cache", dest="cache", action="store_const", const="",
                       help="fetch from the BusTimes API")
    run.add_argument("--allocator", choices=("agentic", "determ", "zahedi", "zahedi-90-lookahead"), help="allocator to use")
    run.add_argument("--interface", choices=("cli", "simulator", "headless"), help="interface to use")
    run.add_argument("--seed", type=int, help="passenger generation seed (also used by simulation mode)")
    run.add_argument('--typical', type=existing_directory, metavar='DIR',
                     help='folder of other .adbas2 files whose average is what agents and the baseline expect')

def clock_time(text: str) -> datetime.timedelta:
    """Parse HH:MM as the time since midnight. Hours up to 47 are allowed, so 25:00 means 1am the next day."""
    hours, _, minutes = text.partition(":")
    if not (hours.isdigit() and minutes.isdigit() and int(hours) < 48 and int(minutes) < 60):
        raise argparse.ArgumentTypeError(f"not a HH:MM time: {text!r}")
    return datetime.timedelta(hours=int(hours), minutes=int(minutes))


def timed_message(text: str) -> tuple[datetime.timedelta, str]:
    """Parse HH:MM=message."""
    when, _, message = text.partition("=")
    if not message:
        raise argparse.ArgumentTypeError(f"not HH:MM=message: {text!r}")
    return clock_time(when), message


def _add_headless_arguments(parser: argparse.ArgumentParser):
    headless = parser.add_argument_group("run mode with --interface headless")
    headless.add_argument("--out", metavar="FILE", help=".json file to save the results to")
    headless.add_argument("--stop-at", type=clock_time, metavar="HH:MM", help="stop early, at this time")
    headless.add_argument("--log", type=timed_message, action="append", metavar="HH:MM=MESSAGE",
                          help="send this message to the allocator at this time (repeat for more)")


def _add_saving_arguments(parser: argparse.ArgumentParser):
    saving = parser.add_argument_group("saving a cache (run and cache modes)")
    save = saving.add_mutually_exclusive_group()
    save.add_argument("--save-cache", type=existing_directory, metavar="DIR",
                      help="directory to save the fetched data to as a .adbas cache")
    save.add_argument("--no-save-cache", action="store_true",
                      help="do not save a cache (run mode only)")


def _add_mapping_arguments(parser: argparse.ArgumentParser):
    mapping = parser.add_argument_group("map-oa, stop-demand and simulation modes")
    mapping.add_argument("--adbas", type=existing_file(".adbas"), metavar="FILE", help=".adbas cache to read")
    mapping.add_argument("--oa-csv", type=existing_file(".oa.csv"), metavar="FILE", help=".oa.csv file to map")
    mapping.add_argument("--invert-polarity", action=argparse.BooleanOptionalAction,
                         help="write one row per Output Area instead of per stop")
    mapping.add_argument("--output-dir", type=existing_directory, metavar="DIR",
                         help="directory to save the output file to")


def _add_demand_arguments(parser: argparse.ArgumentParser):
    demand = parser.add_argument_group("stop-demand mode (also takes --adbas and --output-dir)")
    demand.add_argument("--oa-adbas", type=existing_file(".oa-adbas.csv"), metavar="FILE",
                        help=".oa-adbas.csv file of each Output Area's nearest stop")
    demand.add_argument("--other", nargs=2, action="append", metavar=("ADBAS", "OA_ADBAS"),
                        help="another environment's .adbas cache and .oa-adbas.csv file (repeat for each one)")


def _add_simulation_arguments(parser: argparse.ArgumentParser):
    simulation = parser.add_argument_group("simulation mode (also takes --adbas, --output-dir and --seed)")
    simulation.add_argument("--stop-demand", type=existing_file(".adbas-stop-demand.csv"), metavar="FILE",
                            help=".adbas-stop-demand.csv file of the demand at each stop")
    simulation.add_argument("--adbas-oa", type=existing_file(".adbas-oa.csv"), metavar="FILE",
                            help=".adbas-oa.csv file of each stop's nearest Output Area")


def _add_bundle_arguments(parser: argparse.ArgumentParser):
    bundle = parser.add_argument_group("adbas2 mode (also takes --adbas and --output-dir)")
    bundle.add_argument("--simulation", type=existing_file(".adbas-simulation.json"), metavar="FILE",
                        help=".adbas-simulation.json file to bundle with the cache")


def _add_config_overrides(parser: argparse.ArgumentParser):
    overrides = parser.add_argument_group("config.yaml overrides",
                                          "Each replaces a value from config.yaml for this run only.")
    overrides.add_argument("--model-platform", metavar="NAME", help="model.platform")
    overrides.add_argument("--model-type", metavar="NAME", help="model.type")
    overrides.add_argument("--context-window", type=int, metavar="TOKENS", help="model.context_window")
    overrides.add_argument("--request-options", type=yaml_mapping, metavar="YAML",
                           help="model.request_options, replaced as a whole ('{}' for none)")
    overrides.add_argument("--operator", metavar="CODE", help="environment.national_operator_code")
    overrides.add_argument("--date", type=iso_date, metavar="YYYY-MM-DD", help="environment.date")
    overrides.add_argument("--depot", type=float, nargs=2, action=DepotAction, metavar=("LAT", "LON"),
                           help="environment.depot")
    overrides.add_argument("--hub-name", metavar="NAME", help="environment.hub_name")
    overrides.add_argument("--max-distance", type=float, metavar="MILES", help="mapping.max_distance_miles")
    overrides.add_argument("--default-seed", type=int, metavar="N", help="simulation.default_seed")
    overrides.add_argument("--yearly-urban-rides", type=float, metavar="RIDES", help="demand.yearly_urban_rides")
    overrides.add_argument("--yearly-rural-rides", type=float, metavar="RIDES", help="demand.yearly_rural_rides")
    for day in DAYS:
        overrides.add_argument(f"--{day}-multiplier", type=float, metavar="X", help=f"demand.{day}_multiplier")
    overrides.add_argument("--passenger-flow", type=yaml_passenger_flow, metavar="YAML",
                           help="passenger_flow, replaced as a whole")
    overrides.add_argument("--trip-distance", type=yaml_mapping, metavar="YAML",
                           help="trip_distance, replaced as a whole")
