import asyncio
import sys

# The policy is set before the project imports below, so that it is in place before any of them run
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from startup.arguments import parse_args
from startup.data_modes import create_adbas2, create_cache, create_simulation, create_stop_demand, map_output_areas
from startup.prompts import prompt_for_mode
from startup.run_mode import run_system

# Each mode other than 'run', which is async and so is started separately
DATA_MODES = {
    "cache": create_cache,
    "map-oa": map_output_areas,
    "stop-demand": create_stop_demand,
    "simulation": create_simulation,
    "adbas2": create_adbas2,
}


async def main():
    args = parse_args()
    mode = args.mode or prompt_for_mode()
    if mode == "run":
        await run_system(args)
    else:
        DATA_MODES[mode](args)


if __name__ == "__main__":
    asyncio.run(main())
