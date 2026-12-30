# Scripts

The `main.py` data modes (`cache`, `map-oa`, `stop-demand`, `simulation` and `adbas2`) each work on one file at a time. These Lua scripts run them in bulk, across many operators, dates and seeds.

**To build `.adbas2` files for your own operator, start with [`adbaspipeline.lua`](#adbaspipelinelua---the-whole-pipeline).** It runs every step for you.

## Requirements
* Lua.
* Python with the project's dependencies installed. The scripts call `python`, so activate your virtual environment first.
* An internet connection for any step which creates a cache. No API key is needed, as none of these scripts load a model.

The examples below are run from the base directory of the project. Each script lists its arguments with `--help`.

## The pipeline
| Step | Script | Takes | Creates | Significance |
| --- | --- | --- | --- | --- |
| 1 | `manyadbas.lua` | Operator codes and dates | `.adbas` | Records each operator's buses, trips, stops and timetables, so later steps work from the same data without fetching it again. |
| 2 | `manymapoa.lua` | `.adbas` and a `.oa.csv` | `.adbas-oa.csv` | Links each stop to an Output Area, which tells `simulation` whether the stop is urban or rural. |
| 2 | `manymapoa.lua --invert-polarity` | `.adbas` and a `.oa.csv` | `.oa-adbas.csv` | Links each Output Area to a stop, which shares its population out between stops. |
| 3 | `manystopdemand.lua` | `.adbas` and `.oa-adbas.csv` of the target and other operators | `.adbas-stop-demand.csv` | Estimates how much demand each of the target's stops has. |
| 4 | `manysimulation.lua` | `.adbas`, `.adbas-oa.csv` and `.adbas-stop-demand.csv` | `.adbas-simulation.json` | Turns that demand into passengers boarding and alighting on each trip, one file per seed. |
| 5 | `manyadbas2.lua` | `.adbas` and `.adbas-simulation.json` | `.adbas2` | Bundles the environment and its passengers into a single file. |

The **target** is the operator you want `.adbas2` files for. The **other** operators are only used to work out the target's demand. Leaving one out, or adding one, changes every demand figure, so keep the same set across any results you want to compare.

The file formats are described in the [root README](../README.md#file-formats).

## Before using your own operator
1. **Set the depot.** Change `environment.depot` in `config.yaml` to your operator's depot. None of the scripts take it as an argument. The other `config.yaml` settings also apply, apart from the operator and date, which the scripts supply.
2. **Provide a `.oa.csv` file** covering the areas served by the target and the other operators. See the root README for its format.
3. **Choose other operators.** You need at least one besides the target.
4. **Choose dates in the past.** Only recorded trips are used, so a date which has not happened yet has no data.
5. **Add your vehicle types** to `bustimes_importer/data/additional_bus_specs.json`. Any which are missing are given dummy specifications.

## `adbaspipeline.lua` - the whole pipeline
Runs steps 1 to 5 for each date, using nothing but operator codes, dates, a seed range and a `.oa.csv` file.

```bash
lua scripts/adbaspipeline.lua --operators OTH1 OTH2 --target BRYL --dates 2026-12-09 2026-12-10 --seeds 1 5 --oa-csv example_data/Lincs-OA-Coords-Rurality-Population-Simplified.oa.csv --out output
```

Replace `OTH1` and `OTH2` with the four-character operator codes of your other operators.

| Argument | Meaning |
| --- | --- |
| `--operators` | The other operators. The target may be listed too. |
| `--target` | The one operator to create `.adbas2` files for. |
| `--dates` | One or more `YYYY-MM-DD` dates. |
| `--seeds` | The first and last passenger generation seed, both included. |
| `--oa-csv` | The Output Area file. |
| `--out` | The output directory. |
| `--max-distance` | Optional. The furthest, in miles, a stop and Output Area can be apart and still be linked. |

Each date gets its own `day-month` folder. For example, 9 December 2026 is written to:

```
output/9-12/
    *.adbas               caches for the target and other operators
    adbas-oa/             .adbas-oa.csv files
    oa-adbas/             .oa-adbas.csv files
    adbas-demand/         the target's .adbas-stop-demand.csv file
    adbas-simulation/     one .adbas-simulation.json file per seed
    adbas2/               one .adbas2 file per seed, the finished output
```

Caches which already exist are not fetched again, so a run can be repeated after a failure. Delete a cache to fetch it afresh. A date which fails is reported at the end, and the remaining dates are still built.

## The individual scripts
Use these to run or repeat a single step. They rely on caches keeping the names `main.py` gives them, `OPERATOR_YYYYMMDD.adbas`.

Apart from `manyadbas.lua`, they list anything they could not process. Those which take `.adbas` or `.adbas-simulation.json` files also accept wildcards, such as `output/*.adbas`. All of them accept `--adbas` to give the location of `main.py`, which is found automatically by default.

### `manyadbas.lua`
Creates a cache for every combination of operator and date.

```bash
lua scripts/manyadbas.lua --operators BRYL OTH1 OTH2 --dates 2026-12-09 --out output
```

### `manymapoa.lua`
Maps many caches to Output Areas. Give either `--files`, or `--operators` and `--dates` with `--caches` as the directory holding the caches. `--oa-csv` defaults to the file in `example_data`, and `--max-distance` is optional.

Run it both without and with `--invert-polarity`, as the later steps need both kinds of file.

```bash
lua scripts/manymapoa.lua --files output/*.adbas --out output/adbas-oa
lua scripts/manymapoa.lua --files output/*.adbas --invert-polarity --out output/oa-adbas
```

### `manystopdemand.lua`
Computes the stop demand of each target. A target which is also listed in `--others` is left out of its own others, so the same list can be used for every target. All of the others' files must be present.

```bash
lua scripts/manystopdemand.lua --targets output/BRYL_20261209.adbas --others output/*.adbas --oa-dir output/oa-adbas --out output/adbas-demand
```

### `manysimulation.lua`
Creates a simulation file for every target and every seed in the range, named `OPERATOR_YYYYMMDD_seedN.adbas-simulation.json`. The same seed gives the same file.

```bash
lua scripts/manysimulation.lua --targets output/BRYL_20261209.adbas --demand-dir output/adbas-demand --adbas-oa-dir output/adbas-oa --seeds 1 5 --out output/adbas-simulation
```

### `manyadbas2.lua`
Bundles each simulation file with its cache, which it finds in `--caches` by the operator and date in the file name.

```bash
lua scripts/manyadbas2.lua --simulations output/adbas-simulation/*.adbas-simulation.json --caches output --out output/adbas2
```

## `manyheadless.lua` - running `.adbas2` files in bulk
Runs `.adbas2` files you already have, one after another, in [headless mode](../README.md#headless-mode). It is not part of the pipeline above. Unlike the other scripts, it loads a model when `--allocator` is `agentic`, so that needs your API key and uses tokens for every file.

```bash
lua scripts/manyheadless.lua --files output/9-12/adbas2/*.adbas2 --typical output/9-12/adbas2 --allocator determ --out results/9-12
```

| Argument | Meaning |
| --- | --- |
| `--files` | The `.adbas2` files to run. |
| `--allocator` | `agentic`, `determ`, `zahedi` or `zahedi-90-lookahead`. |
| `--out` | The output directory. |
| `--typical` | Optional. Passed to every run, so all the files must have the same trips and stops as those in it. Run one date at a time when using it. |
| `--stop-at` | Optional. Passed to every run. |
| `--log` | Optional. One or more `HH:MM=MESSAGE`, each in quotes and without double quotes inside. All are sent in every run. |

Results are named after the file and the allocator, such as `BRYL_20261209_seed1_determ.json`. A run whose results are already there and usable is skipped, so the command can be repeated after a failure. Results which are not usable are never overwritten: they are listed at the end, and you can move or delete them to run that file again. The names do not include `--typical`, `--stop-at`, `--log` or the model, so use a different `--out` when you change any of those.

## `analysis/` - summarising results files
Both scripts take a glob of headless results `.json` files, in quotes, and pool them. Neither loads a model. They stop if a file has no `steps`, such as one made before steps were recorded. Agents are grouped by role, so `ASA_0` to `ASA_3` are all `ASA`.

```bash
python scripts/analysis/steps_summary.py "results/9-12/*.json"
python scripts/analysis/count_failures.py "results/9-12/*.json"
```

`steps_summary.py` prints the number of steps and their median, 95th percentile and longest time in seconds, for each role.

`count_failures.py` counts rejected buses and cancellations, rejected IHSA tool calls, tool limits, agent errors (retries apart from giving up) and trips given up on, from each file's agent log. Each count is shown out of that role's steps, with a 95% Wilson interval, or alone if it is more than the steps. Only completed steps are counted, and one step can have several rejections, so these are rates per step rather than the share of steps which failed. `BusConflict` is listed separately, as it is two agents choosing a bus at once rather than a model error. It also saves up to 100 ASA answers, sampled with a fixed seed, to `rationales_to_check.txt` in the current directory, replacing any already there.
