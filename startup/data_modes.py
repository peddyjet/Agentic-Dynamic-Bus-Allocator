"""The modes which only create files: cache, map-oa, stop-demand, simulation and adbas2."""
import argparse
import os
import zipfile

from bustimes_importer.environment.BusTimesApiClient import BusTimesApiClient
from bustimes_importer.environment.CacheWritingClient import CacheWritingClient
from demand_modelling.adbas_to_stop_demand import adbas_to_stop_demand
from demand_modelling.oacsv_to_adbasoacsv import oacsv_to_adbasoacsv
from demand_modelling.stop_demand_to_simulation import stop_demand_to_simulation
from startup.config import load_config
from startup.environment import build_environment_factory, save_cache
from startup.prompts import (prompt_for_directory, prompt_for_file, prompt_for_other_environments,
                             prompt_for_seed)


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _read_csv(path: str) -> str:
    with open(path, "r", encoding="utf-8-sig") as f:
        return f.read()


def create_cache(args: argparse.Namespace):
    """Fetch the configured environment from the BusTimes API and save it as a .adbas cache."""
    env_config = load_config(args)["environment"]
    api_client = CacheWritingClient(BusTimesApiClient())

    print("Fetching data from the BusTimes API...")
    build_environment_factory(env_config, api_client)

    save_cache(api_client, env_config, args.save_cache)


def map_output_areas(args: argparse.Namespace):
    adbas_path = args.adbas or prompt_for_file(".adbas cache", ".adbas")
    oacsv_path = args.oa_csv or prompt_for_file(".oa.csv", ".oa.csv")
    invert_polarity = args.invert_polarity
    if invert_polarity is None:
        invert_polarity = input("Please type 'yes' to invert polarity (one row per Output Area instead of per stop): ").lower() == "yes"
    extension = ".oa-adbas.csv" if invert_polarity else ".adbas-oa.csv"
    output_directory = args.output_dir
    if output_directory is None:
        output_directory = prompt_for_directory(f"the {extension} file")

    config = load_config(args)
    oacsv_to_adbasoacsv(_read_bytes(adbas_path), _read_csv(oacsv_path), output_directory, config["environment"],
                        invert_polarity, config.get("mapping", {}).get("max_distance_miles", 1.0))


def create_stop_demand(args: argparse.Namespace):
    adbas_path = args.adbas or prompt_for_file(".adbas cache", ".adbas")
    oa_adbas_path = args.oa_adbas or prompt_for_file(".oa-adbas.csv", ".oa-adbas.csv")
    others = args.other if args.other is not None else prompt_for_other_environments()
    output_directory = args.output_dir
    if output_directory is None:
        output_directory = prompt_for_directory("the .adbas-stop-demand.csv file")

    adbas_contents = _read_bytes(adbas_path)
    oa_adbas_contents = _read_csv(oa_adbas_path)
    others_contents = [(_read_bytes(adbas), _read_csv(oa_adbas)) for adbas, oa_adbas in others]

    config = load_config(args)
    adbas_to_stop_demand(adbas_contents, oa_adbas_contents, others_contents, output_directory,
                         config["environment"], config["demand"])


def create_simulation(args: argparse.Namespace):
    adbas_path = args.adbas or prompt_for_file(".adbas cache", ".adbas")
    stop_demand_path = args.stop_demand or prompt_for_file(".adbas-stop-demand.csv", ".adbas-stop-demand.csv")
    adbas_oa_path = args.adbas_oa or prompt_for_file(".adbas-oa.csv", ".adbas-oa.csv")
    output_directory = args.output_dir
    if output_directory is None:
        output_directory = prompt_for_directory("the .adbas-simulation.json file")

    adbas_contents = _read_bytes(adbas_path)
    stop_demand_contents = _read_csv(stop_demand_path)
    adbas_oa_contents = _read_csv(adbas_oa_path)

    config = load_config(args)
    seed = args.seed if args.seed is not None else prompt_for_seed(int(config["simulation"]["default_seed"]))
    stop_demand_to_simulation(adbas_contents, stop_demand_contents, adbas_oa_contents, output_directory,
                              config["environment"], config["demand"], config["passenger_flow"],
                              config["trip_distance"], seed)


def create_adbas2(args: argparse.Namespace):
    """Zip a .adbas cache and a .adbas-simulation.json file together as a .adbas2 file."""
    adbas_path = args.adbas or prompt_for_file(".adbas cache", ".adbas")
    simulation_path = args.simulation or prompt_for_file(".adbas-simulation.json", ".adbas-simulation.json")
    output_directory = args.output_dir
    if output_directory is None:
        output_directory = prompt_for_directory("the .adbas2 file")

    name = os.path.basename(simulation_path).removesuffix(".adbas-simulation.json")
    output_file_path = os.path.join(output_directory, f"{name}.adbas2")
    with zipfile.ZipFile(output_file_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in (adbas_path, simulation_path):
            archive.write(path, os.path.basename(path))
    print(f"Saved {output_file_path}")
