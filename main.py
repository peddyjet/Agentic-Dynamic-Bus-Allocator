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


def save_cache(api_client: CacheWritingClient, env_config: dict):
    path = input("Enter directory to save cache to: ")
    while not os.path.isdir(path):
        path = input("Error: enter directory to save cache to: ")

    date = datetime.date(**env_config["date"])
    name = env_config["national_operator_code"] + "_" + date.strftime("%Y%m%d") + ".adbas"
    new_path = os.path.join(path, name)
    api_client.save_to(new_path)
    print(f"Cache saved to {new_path}")


def create_cache(env_config: dict):
    """Fetch the configured environment from the BusTimes API and save it as a .adbas cache."""
    api_client = CacheWritingClient(BusTimesApiClient())

    print("Fetching data from the BusTimes API...")
    build_environment_factory(env_config, api_client)

    save_cache(api_client, env_config)


def prompt_for_file(description: str, extension: str) -> str:
    path = input(f"Enter path to {description} file: ")
    while not (path.endswith(extension) and os.path.isfile(path)):
        path = input(f"Error: enter path to an existing {extension} file: ")
    return path


def map_output_areas():
    adbas_path = prompt_for_file(".adbas cache", ".adbas")
    oacsv_path = prompt_for_file(".oa.csv", ".oa.csv")
    invert_polarity = input("Please type 'yes' to invert polarity (one row per Output Area instead of per stop): ").lower() == "yes"
    extension = ".oa-adbas.csv" if invert_polarity else ".adbas-oa.csv"
    output_directory = input(f"Enter directory to save the {extension} file to: ")
    while not os.path.isdir(output_directory):
        output_directory = input(f"Error: enter directory to save the {extension} file to: ")

    with open(adbas_path, "rb") as f:
        adbas_contents = f.read()
    with open(oacsv_path, "r", encoding="utf-8-sig") as f:
        oacsv_contents = f.read()

    oacsv_to_adbasoacsv(adbas_contents, oacsv_contents, output_directory, load_config()["environment"],
                        invert_polarity)


def choose_mode() -> str:
    while True:
        choice = input("Please type 'run' to start the system, 'cache' to only create a .adbas cache, "
                       "or 'map-oa' to map stops and Output Areas: ")
        if choice in ("run", "cache", "map-oa"):
            return choice
        print("Invalid option. Please try again.")
        print()


async def main():
    mode = choose_mode()
    if mode == "cache":
        create_cache(load_config()["environment"])
        return
    if mode == "map-oa":
        map_output_areas()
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

    if cache_path == "" and \
        input("Please type 'yes' if you want to save API responses to cache.zip for future runs: ").lower() == "yes":
            
        save_cache(api_client, env_config)


    while True:
        choice = input("Please type 'agentic' or 'determ' to continue: ")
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
        choice = input("Please type 'cli' or 'simulator' to continue: ")
        if choice == "cli":
            await run_cli(cai, environment)
            break
        if choice == "simulator":
            default_seed = int(config["simulation"]["default_seed"])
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
