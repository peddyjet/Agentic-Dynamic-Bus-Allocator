"""Loading config.yaml, with any command-line overrides applied."""
import argparse
import os

import yaml

CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.yaml")

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

# argument name -> the (section, key) of config.yaml it overrides
CONFIG_OVERRIDES = {
    "model_platform": ("model", "platform"),
    "model_type": ("model", "type"),
    "context_window": ("model", "context_window"),
    "request_options": ("model", "request_options"),
    "operator": ("environment", "national_operator_code"),
    "date": ("environment", "date"),
    "depot": ("environment", "depot"),
    "hub_name": ("environment", "hub_name"),
    "max_distance": ("mapping", "max_distance_miles"),
    "default_seed": ("simulation", "default_seed"),
    "yearly_urban_rides": ("demand", "yearly_urban_rides"),
    "yearly_rural_rides": ("demand", "yearly_rural_rides"),
    **{f"{day}_multiplier": ("demand", f"{day}_multiplier") for day in DAYS},
}


def load_config(args: argparse.Namespace, path: str = CONFIG_PATH) -> dict:
    """Load config.yaml, replacing any value which was also given as a command-line argument."""
    with open(path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    for argument, (section, key) in CONFIG_OVERRIDES.items():
        value = getattr(args, argument)
        if value is not None:
            config[section] = {**(config.get(section) or {}), key: value}
    if args.passenger_flow is not None:  # A list rather than a section, so it is replaced as a whole
        config["passenger_flow"] = args.passenger_flow
    if args.trip_distance is not None:  # Nested by urban and rural, so it is also replaced as a whole
        config["trip_distance"] = args.trip_distance
    return config
