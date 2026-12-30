"""The run mode: load the model, environment and allocator, then start an interface."""
import argparse
import datetime
import os

from camel.configs import ChatGPTConfig
from camel.models import ModelFactory
from camel.types import ModelPlatformType, ModelType
from dotenv import load_dotenv

from bustimes_importer.environment.BusTimesApiClient import BusTimesApiClient
from bustimes_importer.environment.BusTimesBytesClient import BusTimesBytesClient
from bustimes_importer.environment.BusTimesCachingClient import BusTimesCachingClient
from bustimes_importer.environment.CacheWritingClient import CacheWritingClient
from profiling.AdaptedZahediAllocator import AdaptedZahediAllocator
from profiling.DeterministicBusAllocator import DeterministicBusAllocator
from profiling.PerformanceProfiler import PerformanceProfiler
from reasoning.DynamicBusAllocationFactory import DynamicBusAllocationFactory
from reasoning.environment.Environment import Environment
from reasoning.environment.IncidentStore import IncidentStore
from reasoning.models.agent_exposed_data import AgentExposedData
from simulator.cli import run_cli
from simulator.gui.MainWindow import MainWindow
from simulator.headless import run_headless
from simulator.recorded_passengers import (
    attach_recorded_passengers,
    read_adbas2,
    use_typical_passengers,
)
from startup.config import load_config
from startup.environment import build_environment_factory, save_cache
from startup.prompts import prompt_for_seed


async def run_system(args: argparse.Namespace):
    print("Loading Dotenv... (1/4)")
    load_dotenv()
    config = load_config(args)

    # Select what LLM you want to use as the central reasoning agent
    print("Loading Model... (2/4)")
    model = load_model(config["model"])

    environment = load_environment(args, config["environment"])
    allocator = load_allocator(args.allocator, model, environment, config["environment"].get("hub_name"))
    profiler = PerformanceProfiler(environment, allocator)

    print("Loading finished!\n")
    await start_interface(args, config, model, allocator, environment, profiler)


def resolve_model_type(name: str):
    """Return the camel ModelType member called `name`, else the raw model string (for models camel doesn't list)."""
    return ModelType[name] if name in ModelType.__members__ else name


def load_model(model_config: dict):
    model = ModelFactory.create(
        model_platform=ModelPlatformType[model_config["platform"]],
        model_type=resolve_model_type(model_config["type"]),
        model_config_dict={**ChatGPTConfig().as_dict(), **model_config.get("request_options", {})},
    )

    # camel does not know the context window of models missing from its ModelType enum, so allow it to be configured
    context_window = model_config.get("context_window")
    if context_window:
        model.__class__ = type(type(model).__name__, (type(model),),
                               {"token_limit": property(lambda self: int(context_window))})
    return model


def load_environment(args: argparse.Namespace, env_config: dict) -> Environment:
    # If using the BusTimes API, you may use the following code snippet to generate the reasoning
    # environment and ground truths. If you are doing so, please ensure the buses you are referencing
    # are also inside additional_bus_specs.json
    cache_path = args.cache
    if cache_path is None:
        cache_path = input("Enter path to cache file (leave blank if none): ")
        if cache_path and not cache_path.endswith((".adbas", ".adbas2")):
            cache_path += ".adbas"

        if cache_path and not os.path.isfile(cache_path):
            print("Error: cache file not found. Continuing without cache.")
            cache_path = ""

    simulation = None
    if cache_path.endswith('.adbas2'):
        adbas, simulation = read_adbas2(cache_path)
        api_client = BusTimesBytesClient(adbas)
        # The file says which operator and day it is for, so config.yaml does not have to match
        date = datetime.date.fromisoformat(simulation['date'][:10])
        env_config = {**env_config, 'national_operator_code': simulation['operator'],
                        'date': {'year': date.year, 'month': date.month, 'day': date.day}}
    else:
        api_client = BusTimesCachingClient(cache_path) if cache_path else CacheWritingClient(BusTimesApiClient())

    print("Loading Environment... (3/4)")
    environment_factory = build_environment_factory(env_config, api_client)
    environment = environment_factory.get_environment()
    environment_factory.get_ground_truths()

    if simulation:
        attach_recorded_passengers(environment, simulation)
        if args.typical:
            use_typical_passengers(environment, args.typical, cache_path)
        else:
            print('Warning: no --typical files, so agents and the baseline can see the real passenger numbers.')

    if not isinstance(api_client, CacheWritingClient):
        if args.save_cache:
            print("Ignoring --save-cache: the environment was loaded from a cache.")
    elif args.save_cache:
        save_cache(api_client, env_config, args.save_cache)
    elif not args.no_save_cache and \
            input("Please type 'yes' if you want to save API responses to cache.zip for future runs: ").lower() == "yes":
        save_cache(api_client, env_config)

    return environment


def load_allocator(choice: str | None, model, environment: Environment, hub_name: str | None):
    while True:
        choice = choice or input("Please type 'agentic', 'determ', 'zahedi' or 'zahedi-90-lookahead' to continue: ")
        if choice == "agentic":
            # Create the agent orchestrator
            print("Loading Reasoning System... (4/4)")
            return DynamicBusAllocationFactory(model, environment).construct_instance()

        if choice == "determ":
            # Create the Deterministic Bus Allocator
            print("Loading Allocator... (4/4)")
            return DeterministicBusAllocator(AgentExposedData(environment=environment,
                                                              incident_store=IncidentStore(environment)))
        if choice == "zahedi" or choice == "zahedi-90-lookahead":
            print("Loading Allocator... (4/4)")
            if not hub_name:
                raise ValueError("The Zahedi allocator needs environment.hub_name in config.yaml.")
            return AdaptedZahediAllocator(AgentExposedData(environment=environment,
                                                             incident_store=IncidentStore(environment)), hub_name,
                                                            90 if choice == "zahedi-90-lookahead" else 10)
        print("Invalid option. Please try again.")
        print()
        choice = None


async def start_interface(args: argparse.Namespace, config: dict, model, allocator, environment: Environment,
                          profiler: PerformanceProfiler):
    while True:
        choice = args.interface or input("Please type 'cli' or 'simulator' to continue: ")
        if choice == "headless":
            await run_headless(args, config, model, allocator, environment, profiler)
            return
        if choice == "cli":
            await run_cli(allocator, environment, seed=args.seed)
            return
        if choice == "simulator":
            default_seed = int(config["simulation"]["default_seed"])
            seed = args.seed
            if seed is None:
                seed = prompt_for_seed(default_seed)
            MainWindow.start(allocator, environment, profiler, seed=seed)
            return
        print("Invalid option. Please try again.")
        print()
