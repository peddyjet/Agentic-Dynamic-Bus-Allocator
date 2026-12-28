# Example Data

One example of each file format used by ADBAS, built for Brylaine Travel (`BRYL`) on 9 December 2026. The formats are described in the [root README](../README.md#file-formats).

| File | Contents | Created by |
| --- | --- | --- |
| `Lincs-OA-Coords-Rurality-Population-Simplified.oa.csv` | The Output Areas of Lincolnshire, with their urban or rural status, coordinates (British National Grid) and population. | By hand, from ONS data. |
| `BRYL_20261209.adbas` | The cached buses, trips, stops and timetables. | `cache` |
| `BRYL_20261209.adbas-oa.csv` | Each stop with its nearest Output Area. | `map-oa` |
| `BRYL_20261209.oa-adbas.csv` | Each Output Area with its nearest stop. | `map-oa --invert-polarity` |
| `BRYL_20261209.adbas-stop-demand.csv` | The passenger demand of each stop. | `stop-demand` |
| `BRYL_20261209_seed1.adbas2` | The cache bundled with its simulation data for seed 1. | `adbas2` |

There is no separate `.adbas-simulation.json` file here. It is inside the `.adbas2` file, which is a zip archive.

## Using these files
To run the system on the example cache, from the base directory of the project:

```bash
python main.py run --cache example_data/BRYL_20261209.adbas
```

To run it with the passengers recorded in the `.adbas2` file instead:

```bash
python main.py run --cache example_data/BRYL_20261209_seed1.adbas2
```

As there is only one `.adbas2` file here, there is nothing to pass to `--typical`, so the agents and the deterministic allocator can see the real passenger numbers. See [Running with a `.adbas2` file](../README.md#running-with-a-adbas2-file).

To build files like these for another operator, see the [`scripts` folder](../scripts/README.md).

## References
Bus data is retrieved through the BusTimes API, which takes it from the Bus Open Data Service (BODS) under the Open Government Licence (OGL).

```bibtex
@software{goodwin_jclgoodwinbustimesorg_2026,
  title    = {jclgoodwin/bustimes.org},
  rights   = {{MPL}-2.0},
  url      = {https://github.com/jclgoodwin/bustimes.org},
  abstract = {Every bus stop, route and timetable, using (Geo)Django and things},
  author   = {Goodwin, Joshua},
  urldate  = {2026-02-06},
  date     = {2026-02-06},
  note     = {original-date: 2015-06-20T16:03:25Z},
}

@misc{ons2026oapopulation,
  author       = {{Office for National Statistics}},
  title        = {{Census Output Area Population Estimates (Supporting Information)}: Mid-2025 Edition},
  year         = {2026},
  month        = dec,
  howpublished = {\url{https://www.ons.gov.uk/peoplepopulationandcommunity/populationandmigration/populationestimates/datasets/censusoutputareapopulationestimatessupportinginformation}},
  note         = {Dataset. Accessed: 26 December 2026}
}

@misc{ons2025ruralurban,
  author       = {{Office for National Statistics}},
  title        = {{Rural Urban Classification (2021) of Output Areas in EW}},
  year         = {2025},
  howpublished = {\url{https://open-geography-portalx-ons.hub.arcgis.com/datasets/ons::rural-urban-classification-2021-of-output-areas-in-ew}},
  note         = {Dataset. Accessed: 26 December 2026}
}

@misc{ons2026oacentroids,
  author       = {{Office for National Statistics}},
  title        = {{Output Areas (December 2021) EW Population Weighted Centroids (V4)}},
  year         = {2026},
  howpublished = {\url{https://open-geography-portalx-ons.hub.arcgis.com/datasets/ons::output-areas-december-2021-ew-population-weighted-centroids-v4-}},
  note         = {Dataset. Accessed: 26 December 2026}
}
```
