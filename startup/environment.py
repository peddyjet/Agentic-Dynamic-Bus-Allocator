"""Building an environment from the config, and saving what was fetched for it."""
import datetime
import os

from bustimes_importer.environment.BusTimesApiClient import BusTimesApiClient
from bustimes_importer.environment.CacheWritingClient import CacheWritingClient
from bustimes_importer.environment.EnvironmentFactory import EnvironmentFactory
from startup.prompts import prompt_for_directory


def build_environment_factory(env_config: dict, api_client: BusTimesApiClient) -> EnvironmentFactory:
    depot = env_config["depot"]
    return EnvironmentFactory(env_config["national_operator_code"], datetime.datetime(
        year=env_config["date"]["year"],
        month=env_config["date"]["month"],
        day=env_config["date"]["day"],
    ), depot["latitude"], depot["longitude"], log=True, api_client=api_client)


def save_cache(api_client: CacheWritingClient, env_config: dict, directory: str | None = None):
    if directory is None:
        directory = prompt_for_directory("cache")

    date = datetime.date(**env_config["date"])
    name = env_config["national_operator_code"] + "_" + date.strftime("%Y%m%d") + ".adbas"
    path = os.path.join(directory, name)
    api_client.save_to(path)
    print(f"Cache saved to {path}")
