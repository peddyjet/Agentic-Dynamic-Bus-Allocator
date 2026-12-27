"""Questions asked for anything not given as a command-line argument."""
import os

from startup.arguments import MODES


def prompt_for_mode() -> str:
    while True:
        choice = input("Please type 'run' to start the system, 'cache' to only create a .adbas cache, "
                       "'map-oa' to map stops and Output Areas, 'stop-demand' to compute the demand at each stop, "
                       "'simulation' to create the passenger simulation data, "
                       "or 'adbas2' to bundle a cache and its simulation data: ")
        if choice in MODES:
            return choice
        print("Invalid option. Please try again.")
        print()


def prompt_for_file(description: str, extension: str) -> str:
    path = input(f"Enter path to {description} file: ")
    while not (path.endswith(extension) and os.path.isfile(path)):
        path = input(f"Error: enter path to an existing {extension} file: ")
    return path


def prompt_for_directory(description: str) -> str:
    """Ask for an existing directory to save `description` to."""
    path = input(f"Enter directory to save {description} to: ")
    while not os.path.isdir(path):
        path = input(f"Error: enter directory to save {description} to: ")
    return path


def prompt_for_seed(default_seed: int) -> int:
    try:
        return int(input(f"Enter passenger generation seed (default {default_seed}): ") or default_seed)
    except ValueError:
        return default_seed


def prompt_for_other_environments() -> list[tuple[str, str]]:
    others = []
    while True:
        adbas = input("Enter path to another environment's .adbas cache file (leave blank to finish): ")
        if not adbas:
            return others
        if not (adbas.endswith(".adbas") and os.path.isfile(adbas)):
            print("Error: not an existing .adbas file.")
            continue
        others.append((adbas, prompt_for_file("its .oa-adbas.csv", ".oa-adbas.csv")))
