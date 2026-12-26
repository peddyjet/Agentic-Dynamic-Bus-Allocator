import argparse
import sys
import os
import datetime
import asyncio

import yaml

from bustimes_importer.environment.CacheWritingClient import CacheWritingClient
from bustimes_importer.environment.BusTimesCachingClient import BusTimesCachingClient
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
from bustimes_importer.environment.BusTimesApiClient import BusTimesApiClient
from dotenv import load_dotenv
from camel.models import ModelFactory
from camel.types import ModelPlatformType, ModelType
from camel.configs import ChatGPTConfig
from demand_modelling.oacsv_to_adbasoacsv import oacsv_to_adbasoacsv
from bustimes_importer.environment.EnvironmentFactory import EnvironmentFactory
from profiling.DeterministicBusAllocator import DeterministicBusAllocator
from reasoning.environment.IncidentStore import IncidentStore
from reasoning.models.agent_exposed_data import AgentExposedData
from simulator.cli import run_cli
from reasoning.DynamicBusAllocationFactory import DynamicBusAllocationFactory
from reasoning.agent_interface.ComputationalAgentInterface import ComputationalAgentInterface
from reasoning.environment.Environment import Environment
from simulator.gui.MainWindow import MainWindow
from profiling.PerformanceProfiler import PerformanceProfiler

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yaml")


def load_config(path: str = CONFIG_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def resolve_model_type(name: str):
    """Return the camel ModelType member called `name`, else the raw model string (for models camel doesn't list)."""
    return ModelType[name] if name in ModelType.__members__ else name


def build_environment_factory(env_config: dict, api_client: BusTimesApiClient) -> EnvironmentFactory:
    depot = env_config["depot"]
    return EnvironmentFactory(env_config["national_operator_code"], datetime.datetime(
        year=env_config["date"]["year"],
        month=env_config["date"]["month"],
        day=env_config["date"]["day"],
    ), depot["latitude"], depot["longitude"], log=True, api_client=api_client)


def existing_directory(path: str) -> str:
    if not os.path.isdir(path):
        raise argparse.ArgumentTypeError(f"not an existing directory: {path!r}")
    return path


def existing_file(extension: str):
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
    if not path.endswith(".adbas"):
        path += ".adbas"
    return existing_file(".adbas")(path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Agentic Dynamic Bus Allocator. Each argument answers one of the program's questions; "
                    "any question left unanswered is asked interactively.")
    parser.add_argument("mode", nargs="?", choices=("run", "cache", "map-oa"),
                        help="run the system, only create a .adbas cache, or map stops and Output Areas")

    run = parser.add_argument_group("run mode")
    cache = run.add_mutually_exclusive_group()
    cache.add_argument("--cache", type=cache_file, metavar="FILE", help=".adbas cache file to load")
    cache.add_argument("--no-cache", dest="cache", action="store_const", const="",
                       help="fetch from the BusTimes API")
    run.add_argument("--allocator", choices=("agentic", "determ"), help="allocator to use")
    run.add_argument("--interface", choices=("cli", "simulator"), help="interface to use")
    run.add_argument("--seed", type=int, help="passenger generation seed")

    saving = parser.add_argument_group("saving a cache (run and cache modes)")
    save = saving.add_mutually_exclusive_group()
    save.add_argument("--save-cache", type=existing_directory, metavar="DIR",
                      help="directory to save the fetched data to as a .adbas cache")
    save.add_argument("--no-save-cache", action="store_true",
                      help="do not save a cache (run mode only)")

    mapping = parser.add_argument_group("map-oa mode")
    mapping.add_argument("--adbas", type=existing_file(".adbas"), metavar="FILE", help=".adbas cache to map")
    mapping.add_argument("--oa-csv", type=existing_file(".oa.csv"), metavar="FILE", help=".oa.csv file to map")
    mapping.add_argument("--invert-polarity", action=argparse.BooleanOptionalAction,
                         help="write one row per Output Area instead of per stop")
    mapping.add_argument("--output-dir", type=existing_directory, metavar="DIR",
                         help="directory to save the mapping to")

    return parser.parse_args(argv)


def save_cache(api_client: CacheWritingClient, env_config: dict, path: str | None = None):
    if path is None:
        path = input("Enter directory to save cache to: ")
        while not os.path.isdir(path):
            path = input("Error: enter directory to save cache to: ")

    date = datetime.date(**env_config["date"])
    name = env_config["national_operator_code"] + "_" + date.strftime("%Y%m%d") + ".adbas"
    new_path = os.path.join(path, name)
    api_client.save_to(new_path)
    print(f"Cache saved to {new_path}")


def create_cache(env_config: dict, save_directory: str | None = None):
    """Fetch the configured environment from the BusTimes API and save it as a .adbas cache."""
    api_client = CacheWritingClient(BusTimesApiClient())

    print("Fetching data from the BusTimes API...")
    build_environment_factory(env_config, api_client)

    save_cache(api_client, env_config, save_directory)


def prompt_for_file(description: str, extension: str) -> str:
    path = input(f"Enter path to {description} file: ")
    while not (path.endswith(extension) and os.path.isfile(path)):
        path = input(f"Error: enter path to an existing {extension} file: ")
    return path


def map_output_areas(args: argparse.Namespace):
    adbas_path = args.adbas or prompt_for_file(".adbas cache", ".adbas")
    oacsv_path = args.oa_csv or prompt_for_file(".oa.csv", ".oa.csv")
    invert_polarity = args.invert_polarity
    if invert_polarity is None:
        invert_polarity = input("Please type 'yes' to invert polarity (one row per Output Area instead of per stop): ").lower() == "yes"
    extension = ".oa-adbas.csv" if invert_polarity else ".adbas-oa.csv"
    output_directory = args.output_dir
    if output_directory is None:
        output_directory = input(f"Enter directory to save the {extension} file to: ")
        while not os.path.isdir(output_directory):
            output_directory = input(f"Error: enter directory to save the {extension} file to: ")

    with open(adbas_path, "rb") as f:
        adbas_contents = f.read()
    with open(oacsv_path, "r", encoding="utf-8-sig") as f:
        oacsv_contents = f.read()

    config = load_config()
    oacsv_to_adbasoacsv(adbas_contents, oacsv_contents, output_directory, config["environment"],
                        invert_polarity, config.get("mapping", {}).get("max_distance_miles", 1.0))


def choose_mode() -> str:
    while True:
        choice = input("Please type 'run' to start the system, 'cache' to only create a .adbas cache, "
                       "or 'map-oa' to map stops and Output Areas: ")
        if choice in ("run", "cache", "map-oa"):
            return choice
        print("Invalid option. Please try again.")
        print()


async def main():
    args = parse_args()
    mode = args.mode or choose_mode()
    if mode == "cache":
        create_cache(load_config()["environment"], args.save_cache)
        return
    if mode == "map-oa":
        map_output_areas(args)
        return

    print("Loading Dotenv... (1/4)")
    load_dotenv()
    config = load_config()

    # Select what LLM you want to use as the central reasoning agent

    print("Loading Model... (2/4)")
    model = ModelFactory.create(
        model_platform=ModelPlatformType[config["model"]["platform"]],
        model_type=resolve_model_type(config["model"]["type"]),
        model_config_dict={**ChatGPTConfig().as_dict(), **config["model"].get("request_options", {})},
    )

    # camel does not know the context window of models missing from its ModelType enum, so allow it to be configured
    context_window = config["model"].get("context_window")
    if context_window:
        model.__class__ = type(type(model).__name__, (type(model),),
                               {"token_limit": property(lambda self: int(context_window))})

    # If using the BusTimes API, you may use the following code snippet to generate the reasoning
    # environment and ground truths. If you are doing so, please ensure the buses you are referencing
    # are also inside additional_bus_specs.json
    cache_path = args.cache
    if cache_path is None:
        cache_path = input("Enter path to cache file (leave blank if none): ")
        if cache_path and not cache_path.endswith(".adbas"):
            cache_path += ".adbas"

        if cache_path and not os.path.isfile(cache_path):
            print("Error: cache file not found. Continuing without cache.")
            cache_path = ""

    api_client = BusTimesCachingClient(cache_path) if cache_path else CacheWritingClient(BusTimesApiClient())

    print("Loading Environment... (3/4)")
    env_config = config["environment"]
    environment_factory = build_environment_factory(env_config, api_client)
    environment = environment_factory.get_environment()
    gt = environment_factory.get_ground_truths()

    if cache_path:
        if args.save_cache:
            print("Ignoring --save-cache: the environment was loaded from a cache.")
    elif args.save_cache:
        save_cache(api_client, env_config, args.save_cache)
    elif not args.no_save_cache and \
        input("Please type 'yes' if you want to save API responses to cache.zip for future runs: ").lower() == "yes":

        save_cache(api_client, env_config)


    while True:
        choice = args.allocator or input("Please type 'agentic' or 'determ' to continue: ")
        if choice == "agentic":
            # Create the agent orchestrator
            print("Loading Reasoning System... (4/4)")
            factory = DynamicBusAllocationFactory(model, environment)
            cai = factory.construct_instance()
            break

        if choice == "determ":
            # Create the Deterministic Bus Allocator
            print("Loading Allocator... (4/4)")
            cai = DeterministicBusAllocator(AgentExposedData(environment=environment,
                                                             incident_store=IncidentStore(environment)))
            break
        print("Invalid option. Please try again.")
        print()

    profiler = PerformanceProfiler(environment, cai)

    print("Loading finished!\n")
    while True:
        choice = args.interface or input("Please type 'cli' or 'simulator' to continue: ")
        if choice == "cli":
            await run_cli(cai, environment, seed=args.seed)
            break
        if choice == "simulator":
            default_seed = int(config["simulation"]["default_seed"])
            seed = args.seed
            if seed is None:
                try:
                    seed = int(input(f"Enter passenger generation seed (default {default_seed}): ") or default_seed)
                except ValueError:
                    seed = default_seed
            MainWindow.start(cai, environment, profiler, seed=seed)
            break
        print("Invalid option. Please try again.")
        print()


if __name__ == "__main__":
    asyncio.run(main())
