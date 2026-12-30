# Agentic Dynamic Bus Allocation System (ADBAS)

[![DOI](https://zenodo.org/badge/1145612520.svg)](https://doi.org/10.5281/zenodo.20601140)
![GitHub Release](https://img.shields.io/github/v/release/peddyjet/Agentic-Dynamic-Bus-Allocator)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/)
[![Lua 5.1](https://img.shields.io/badge/lua-5.1-blue.svg)](https://www.lua.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![GitHub Stars](https://img.shields.io/github/stars/peddyjet/Agentic-Dynamic-Bus-Allocator?style=social)](https://github.com/peddyjet/Agentic-Dynamic-Bus-Allocator/stargazers)

This is the repository regarding the Agentic DBA system, defined in "Agentic Artificial Intelligence applied to Dynamic Bus Allocation", by Katie Page, 2026 (submitted in part for BSc Computer Science at the University of Lincoln). The dissertation  is held internally by the university; however, it may be accessed on request by contacting me directly. The publicly available research paper for ADBAS is forthcoming.

The bustimes\_importer system uses the BusTimes API, which retrieves data from the Bus Open Data Service (BODS), under the Open Government License (OGL)

## Citation
If you use ADBAS in your research, please cite:

```bibtex
@software{page2026adbas,
  author    = {Katie Page},
  title     = {Agentic Dynamic Bus Allocator (ADBAS)},
  year      = {2026},
  doi       = {10.5281/zenodo.20601140},
  url       = {https://github.com/peddyjet/Agentic-Dynamic-Bus-Allocator}
}
```

# Running the program
To run the program, the following dependencies must be met:
```md
- camel-ai
- python-dotenv
- numpy
- PyQt6
- requests
- haversine
- pydantic
- qtawesome
```

The full list can be found in `requirements.txt`, assuming a Microsoft Windows operating system.

It is highly recommended that you run the project inside a python virtual environment (venv) to maintain consistency between dependency locations.

By default, the system uses `deepseek-flash` (by DeepSeek) for its reasoning agent. Consequently, a `DEEPSEEK_API_KEY` must be stored inside a `.env` file in the base directory of the project. **Do not include the .env file in any fork of the project, as this will compromise your key.** As DeepSeek's flash models are often open-weights, you may also opt to self-host the model. If you wish to do this, serve the model through an OpenAI-compatible server with tool calling enabled (e.g. vLLM), then set platform to VLLM and type to the name your server gives the model in `config.yaml`. Set VLLM_BASE_URL in your .env file to the server's address (e.g. http://localhost:8000/v1), and update the `thinking` and `context_window` parameters in `config.yaml` as required.

When the program starts, type `run` to use the system, or `cache` to only create a `.adbas` cache for the operator and date in `config.yaml`. The `cache` option asks for a directory to save to and then exits, without loading a model or needing an API key. The `map-oa` option takes a `.adbas` cache, a `.oa.csv` file and an output directory, and imports the stops, services and trips from the cache (not the buses) using the settings in `config.yaml`. It writes a `.adbas-oa.csv` file with each stop alongside its nearest Output Area or, if you choose to invert polarity, a `.oa-adbas.csv` file with each Output Area alongside its nearest stop. A link longer than `max_distance_miles` in `config.yaml` (1 mile by default, measured as haversine distance) is not made, so that stop or Output Area is left out of the file.

The `stop-demand` option creates a `.adbas-stop-demand.csv` file for a target environment, using other environments alongside it. It takes the target's `.adbas` cache and `.oa-adbas.csv` file, then a `.adbas` cache and `.oa-adbas.csv` file for each other environment, and an output directory. The operator and date in `config.yaml` must match the target cache; those of the other caches are read from the caches themselves.

The `simulation` option creates a `.adbas-simulation.json` file from the target's `.adbas` cache, `.adbas-stop-demand.csv` file and `.adbas-oa.csv` file (not inverted). The operator and date in `config.yaml` must match the cache. Boarding follows the stop demand, the day of the week and, for services with more or fewer than two trips a day, the time of day; how far those passengers ride follows `trip_distance`. A stop's demand for an hour is shared between those trips leaving it in that hour. A service with exactly two trips a day is treated as a school, contract or other special service: on the earlier trip pick ups are even and about 80% ride to the last stop, and the later trip is the reverse. The same seed gives the same file.

The `adbas2` option zips a `.adbas` cache and a `.adbas-simulation.json` file into a `.adbas2` file, named after the simulation file.

To create these files in bulk, and especially if you want to build your own operator's `.adbas2` file, see the [`scripts` folder](scripts/README.md).

## Running with a `.adbas2` file
The `run` option accepts a `.adbas2` file wherever it accepts a `.adbas` cache, either with `--cache` or at the cache prompt (include the `.adbas2` extension, as `.adbas` is assumed otherwise). The operator and date are read from the file, so those in `config.yaml` do not have to match.

The passengers then come from the file rather than being generated as the simulation runs:
* Passengers arrive at each stop at the times recorded in the file.
* The number getting off follows the file. If a full bus has left people behind, the same share of those on board gets off.
* Random demand surges are turned off.
* The seed still changes traffic delays, but not when passengers turn up. To run different passengers, use a `.adbas2` file built with a different seed.

By default, the agents and the deterministic allocator expect exactly the number of passengers who will turn up, and a warning is printed. To stop this, pass `--typical DIR`, a folder of other `.adbas2` files. The expected number at each stop of each trip is then their average. The file being run is left out of the average if it is in that folder, and every other file must have the same trips and stops. There is no prompt for this, so it can only be given as an argument.

```bash
python main.py run --cache output/9-12/adbas2/BRYL_20261209_seed1.adbas2 --typical output/9-12/adbas2 --allocator determ --interface simulator
```

This example needs files for more than one seed, which the [`scripts` folder](scripts/README.md) can create.

## Headless mode
`--interface headless` runs the whole day without a window or any interaction once started, then saves the results to a file. It needs a `.adbas2` file and `--out`, the `.json` file to save to, which there is no prompt for. An existing results file is never overwritten.

```bash
python main.py run --cache output/9-12/adbas2/BRYL_20261209_seed1.adbas2 --typical output/9-12/adbas2 --allocator determ --interface headless --out results/seed1.json
```

The simulation moves in one minute steps, as in the simulator window, and waits for the allocator to finish working before each next step. It ends once the last trip is due to have ended and no bus has trips left to run, or at the time given with `--stop-at`.

`--log` sends a message to the agents at a set time, for example to report an incident, and can be repeated. The deterministic and both Zahedi allocators ignore these messages. Times are `HH:MM` on the day in the file, where hours of 24 and over fall on the next day (`25:00` is 1am), and every `--log` time must be before `--stop-at`.

```bash
python main.py run --cache output/9-12/adbas2/BRYL_20261209_seed1.adbas2 --typical output/9-12/adbas2 --allocator agentic --interface headless --out results/breakdown.json --log "08:30=A bus has broken down" --stop-at 12:00
```

Three files are written, named after `--out`:
* The `.json` file holds the settings of the run (including the file's hash, the model, the seed and the git commit), totals such as passengers boarded and left behind, trips cancelled and delays, the incidents, the agent log, and a summary of each trip with the buses that served it. `steps` lists each completed allocator step, with its `agent`, how many `seconds` it took and the `simulated_time`. In `totals`, `delay_sum_seconds` and `delays_recorded` are the sum and number of the recorded delays. See the [analysis scripts](scripts/README.md#analysis---summarising-results-files) to summarise these.
* The `.log` file holds the agent log, one line per message.
* The `.calls.jsonl` file holds what was sent to the model and what it replied, one line per request.

If an agent gives up on a step (usually because of the API), or buses are still running 48 hours after midnight, the program ends with a warning not to use the results.

To run many `.adbas2` files at once, see [`manyheadless.lua`](scripts/README.md#manyheadlesslua---running-adbas2-files-in-bulk).

## Command-line arguments
To help with automating parts of ADBAS, a set of CLI arguments are provided. Every question asked at startup can instead be answered with an argument. Any question you do not answer is still asked, so if you would like a guided experience, simply run `python main.py`. Run `python main.py --help` for the full list of commands possible.

| Argument | Answers |
| --- | --- |
| `run`, `cache`, `map-oa`, `stop-demand`, `simulation` or `adbas2` | The mode (given first, without `--`). |
| `--cache FILE` / `--no-cache` | Which `.adbas` or `.adbas2` file to load, if any (`run`). |
| `--typical DIR` | Other `.adbas2` files whose average is the expected passenger numbers (`run` with a `.adbas2` file). |
| `--save-cache DIR` / `--no-save-cache` | Whether and where to save fetched data as a cache (`run`; `cache` takes `--save-cache` only). |
| `--allocator agentic\|determ\|zahedi\|zahedi-90-lookahead` | Which allocator to use (`run`). `zahedi` allocates trips 10 minutes ahead and `zahedi-90-lookahead` 90 minutes ahead, except in the first two hours of the day, when both allocate 2 hours ahead. |
| `--interface cli\|simulator\|headless` | Which interface to use (`run`). |
| `--seed N` | The passenger generation seed, for any interface or `simulation`. It does not change the passengers of a `.adbas2` file. |
| `--out FILE` | The `.json` file to save results to (`run` with `--interface headless`). |
| `--stop-at HH:MM` | The time to stop early (headless). |
| `--log HH:MM=MESSAGE` | A message to send to the allocator at that time, repeated for each one (headless). |
| `--adbas FILE`, `--output-dir DIR` | The input cache and output directory (`map-oa`, `stop-demand`, `simulation`, `adbas2`). |
| `--oa-csv FILE` | The Output Area file (`map-oa`). |
| `--invert-polarity` / `--no-invert-polarity` | Whether to write one row per Output Area (`map-oa`). |
| `--oa-adbas FILE` | The target's mapping file (`stop-demand`). |
| `--other ADBAS OA_ADBAS` | Another environment's cache and mapping, repeated for each one (`stop-demand`). |
| `--stop-demand FILE` | The target's stop demand file (`simulation`). |
| `--adbas-oa FILE` | The target's stop mapping file, for urban or rural status (`simulation`). |
| `--simulation FILE` | The simulation file to bundle (`adbas2`). |

For example:
```bash
python main.py run --cache example_data/BRYL_20261209.adbas --allocator determ --interface simulator --seed 42
python main.py map-oa --adbas example_data/BRYL_20261209.adbas --oa-csv example_data/Lincs-OA-Coords-Rurality-Population-Simplified.oa.csv --no-invert-polarity --output-dir .
python main.py stop-demand --adbas target.adbas --oa-adbas target.oa-adbas.csv --other other1.adbas other1.oa-adbas.csv --other other2.adbas other2.oa-adbas.csv --output-dir .
python main.py simulation --adbas target.adbas --stop-demand target.adbas-stop-demand.csv --adbas-oa target.adbas-oa.csv --output-dir .
python main.py adbas2 --adbas target.adbas --simulation target.adbas-simulation.json --output-dir .
```

## Configuration (`config.yaml`)
`config.yaml` in the base directory controls the environment the simulation is built from, so you can change the scenario without editing any code.

Any of its values can also be overridden from the command line. An override applies to that run only and leaves the file unchanged.

| Argument | Overrides |
| --- | --- |
| `--model-platform NAME` | `model.platform` |
| `--model-type NAME` | `model.type` |
| `--context-window TOKENS` | `model.context_window` |
| `--request-options YAML` | `model.request_options`, replaced as a whole (`"{}"` for none) |
| `--operator CODE` | `environment.national_operator_code` |
| `--date YYYY-MM-DD` | `environment.date` |
| `--depot LAT LON` | `environment.depot` |
| `--hub-name NAME` | `environment.hub_name` |
| `--max-distance MILES` | `mapping.max_distance_miles` |
| `--default-seed N` | `simulation.default_seed` |
| `--yearly-urban-rides RIDES` | `demand.yearly_urban_rides` |
| `--yearly-rural-rides RIDES` | `demand.yearly_rural_rides` |
| `--monday-multiplier X` to `--sunday-multiplier X` | `demand.monday_multiplier` to `demand.sunday_multiplier` |
| `--passenger-flow YAML` | `passenger_flow`, replaced as a whole |
| `--trip-distance YAML` | `trip_distance`, replaced as a whole |

For example, to create a cache for a different day:
```bash
python main.py cache --date 2026-12-10 --save-cache example_data
```

| Section | Key | Purpose |
| --- | --- | --- |
| `model` | `platform`, `type` | The reasoning LLM, given as the names of `camel.types.ModelPlatformType` and `ModelType` members (default `DEEPSEEK` / `deepseek-flash`). If `type` is not a `ModelType` member name, it is passed to the provider as a raw model name (e.g. `deepseek-chat`). If you change platform, set the matching API key in `.env`. |
| `model` | `context_window` | Optional context window of the model in tokens. Only needed for models camel does not list (otherwise camel logs `Unknown model ... context window size not defined` and assumes ~1 billion tokens, so it never trims history). |
| `model` | `request_options` | Optional extra request parameters merged into every model call. The default disables DeepSeek's thinking mode, which fails with `reasoning_content must be passed back` errors because camel does not return it. Remove for other providers. |
| `environment` | `national_operator_code` | Four-character BODS operator code whose buses and trips are imported (default `BRYL`, Brylaine Travel). |
| `environment` | `date` (`year`, `month`, `day`) | The day of operation to simulate. Timetables, buses and trips are fetched for this date. |
| `environment` | `depot` (`latitude`, `longitude`) | The depot location buses start from and return to. |
| `environment` | `hub_name` | The Zahedi allocators' hub: every stop whose name starts with this (default `Boston Bus Station`). |
| `mapping` | `max_distance_miles` | The furthest a stop and Output Area can be apart and still be linked by `map-oa` (default `1.0`). |
| `demand` | `yearly_urban_rides`, `yearly_rural_rides` | Bus rides per person per year in urban and rural areas, for computing demand (default `19.6` and `12.2`). |
| `demand` | `monday_multiplier` to `sunday_multiplier` | Demand multiplier for each day of the week, for `simulation`. |
| `passenger_flow` | list of `hour`, `average` | Percentage of weekday trips starting in each hour (DfT National Travel Survey, table NTS0502b), for `simulation`. |
| `trip_distance` | `urban`, `rural` (`average_miles`, `bands`) | Share of local bus trips in each distance band, and the average distance (DfT National Travel Survey, tables NTS9916b and NTS0319d), for `simulation`. |
| `simulation` | `default_seed` | Default passenger generation seed, used when none is entered in the simulator. |

For example, to simulate a different operator on a different day, change `national_operator_code` and `date`, and set the `depot` coordinates to that operator's depot. Cache files (`.adbas`) are specific to an operator and date, so use a matching cache or leave the cache prompt blank to fetch fresh data. A `.adbas2` file sets the operator and date itself.

All testing for ADBAS was performed using the Brylaine Travel operator, as defined as the default in `config.yaml`. `bustimes_importer/data` contains additional data regarding bus specifications in Brylaine's fleet on the chosen day of testing. A vehicle type missing from that file is imported as an `Unknown Bus` with typical dummy specifications, and a warning is printed. Consequently, if you change the operator, you may want to add its vehicle types to `bustimes_importer/data/additional_bus_specs.json`.

## Quickstart
```bash
echo DEEPSEEK_API_KEY=your_api_key > .env
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

All other runs, you may run
```bash
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
python main.py
```

# File Formats
A number of file formats are used in the project. One of each can be found in `example_data`. These are described below:
* `.adbas` - A cache file containing the environment for a given operator and date. This is created by the `cache` option in `main.py`, and is loaded when running the simulation. It contains all buses, trips, stops, and timetables for the operator on that day.
* `.oa.csv` - A CSV file in the format `OA|URB_RUR|X|Y|POP` meaning `ONS Output Area | Urban/Rural | X coordinate | Y coordinate | Population`. This is used to define the population distribution for the simulation. The default file is `example_data\Lincs-OA-Coords-Rurality-Population-Simplified.oa.csv`, which contains the population distribution for Lincolnshire. **This must be created manually, as it is heavily dependent on ONS data and the area being simulated.**
* `.adbas-oa.csv` - A CSV file containing a mapping of Stops to ONS Output Areas. This is used to determine the urban density at each Stop, and is only required when manually generating passenger demand files.
* `.oa-adbas.csv` - A `.adbas-oa.csv` file, which is grouped by the `OA` column and not the Stop's column. This is used to determine the nearest Stop to each Output Area, and is only required when manually generating passenger demand files.
* `.adbas-stop-demand.csv` - A CSV file containing the passenger demand value for each Stop across the day. This is used to generate the `.adbas-simulation.json` file, and is only required when manually generating passenger demand files. Computing it requires a `.adbas` and `.oa-adbas.csv` for the target and for each other environment.
* `.adbas-simulation.json` - A JSON file containing, for each Calling Point of each trip, the passengers getting on in each minute of the 20 minutes leading up to departure (`passenger_flow`) and the number getting off (`outtake`).
* `.adbas2` - A cache file containing the contents of a `.adbas` file and a `.adbas-simulation.json` file, so that the simulation can be run on those passengers from a single file. See [Running with a `.adbas2` file](#running-with-a-adbas2-file).

# AI Usage Declaration
Generative AI was used in this project in the following ways:
* To power all AI agents across the ADBAS system, including the CRA, IHSA and ASA.
* To aid in the debugging of the system, by generating code snippets and explanations for the developer.
* To maintain the README files for the project, including this one and the `scripts/README.md` file.
* To aid in the startup system of the project, beyond what had been completed by the release of version `v1.0.0`.
* To generate some of the Lua scripts present, which automate the creation of various ADBAS deliverables.
* To generate the analysis scripts present, which aid in the summarisation of headless results files.
* To aid in the creation and integration of the demand modelling system, which would otherwise have been a complex and time-consuming task despite not being the focus of the project. This includes the creation of subroutines and boilerplate, for which the developer then wrote the primary logic.
* To generate the headless simulator interface, which was not part of the original project specification but was added to allow for automated testing and simulation of the system. The developer checked all parts of the code written, adding additional comments for clarity and to validate the code acts as intended.
* To aid in the writing of commit messages, descriptions and pull request prose.
* To aid in the creation of the example `.oa.csv` file, sourced manually from ONS data and verified by the developer. References for this may be found in the `example_data` README file.
* To debug and validate the Adapted Zahedi allocator, to ensure it worked as intended and per the specifications of the original paper. The developer checked all parts of the code written and developed the routines to be validated by the AI, adding additional comments for clarity and to validate the code acts as intended.

ADBAS agents were tested using `DeepSeek-V4.1-Flash-1214` and `GPT-5-Mini` models, with the latter being used as the default before its deprecation. Anthropic models such as `Opus 5.6` and `Sonnet 5.6` were used for all other purposes, excluding code autocompletion conducted by GitHub Copilot.
