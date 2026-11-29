# Siting solar on the Texas A&M campus: inventory, design and portfolios

MEEN 439/739 Solar Energy Engineering, Team 4 (Felipe Martinez, Kasi Viswanath, Vildan Turan,
Ahmet Kutay Aydogan).

This repository is a reproducible pipeline for the **main College Station campus**: a 3 km × 3 km tile
(RELLIS and the farms are out of scope). Its steps:

1. **Inventory:** every TAMU rooftop, garage top, surface parking lot and open-land tract, screened by
   ownership, type and size.
2. **Measurement:** each site is measured from LiDAR (roof planes, obstacles, setbacks, trees) and
   checked against the 30 cm imagery.
3. **Shading and SAM inputs:** per-site shading from LiDAR horizons and the College Station TMY,
   written as PySAM (PVWatts v8) inputs.
4. **Energy:** PySAM run for all 1,062 sections.
5. **Design sweeps:** tilt, ground coverage ratio (GCR), fixed vs. tracker and DC/AC, inside a
   practical envelope.
6. **Portfolios:** least land, least cost, maximum output and grid-limited, each scored hour by hour
   against the FY2026 campus load.
7. **Explorer and Claude:** a web page to build portfolios with a slider, or by asking Claude in plain
   language through an MCP server over the same data ([Claude harness](#claude-harness-harness)).

Everything runs for **two LiDAR surveys kept separate**: 2017 (USGS 3DEP) and 2025 (TNRIS StratMap).

---

## Quick start

```bash
git clone <this repo> solar_project && cd solar_project

# 1. environment (conda-forge, ~5 min)
conda env create -f environment.yml
conda activate solar

# 2. data: unzip solar_data.zip in the repo root (creates tamu_land_resources/ and data/raw/)
unzip solar_data.zip

# 3. run everything (~10 min, both LiDAR years)
./run_all.sh            # or: ./run_all.sh 2025   for one vintage

# 4. interactive explorer
./serve.sh              # then open http://localhost:8000  (Ctrl+C to stop; ./serve.sh 8080 for another port)
# or, with the Ask Claude box (needs Claude Code and a Claude login):
python harness/web_server.py --model sonnet
```

To run a single step without activating the env, use `./run.sh scripts/<step>.py --vintage 2025`.
`run.sh` finds `<conda base>/envs/solar`; set `SOLAR_ENV=/path/to/env` if your env lives somewhere else.

**Windows.** `run.sh` / `run_all.sh` expect a Linux/macOS env layout (`envs/solar/bin/python`) and fail on
Windows. Use the cross-platform runner with the env's Python instead (takes ~18 min on a laptop):
```bash
python run_all.py                  # with `conda activate solar`; or: python run_all.py 2025   for one vintage
C:\Users\<you>\anaconda3\envs\solar\python.exe run_all.py      # without activating the env
python run_all.py --dry-run        # list the steps only
python -m http.server 8000 --bind 127.0.0.1 -d webapp           # instead of ./serve.sh
python harness/web_server.py --model sonnet                     # or this, with Ask Claude
```

### What is in `solar_data.zip` (not in git)
| Path | Content | Size |
|---|---|---|
| `tamu_land_resources/tif/merged_tamu_esri_30cm.tif` | Esri World Imagery, 30 cm, campus tile | 150 MB |
| `tamu_land_resources/laz/merged_tamu.laz` | USGS 3DEP LiDAR, flown 2017-01-08 | 150 MB |
| `tamu_land_resources/laz/merged_tamu_2025.laz` | StratMap 2025 50 cm LiDAR, flown 2025-01-13: 9 tiles merged and cropped by `scripts/merge_lidar_2025.py` | 265 MB |
| `tamu_land_resources/osm/merged_tamu_osm.gpkg` | OpenStreetMap extract | 3 MB |
| `data/raw/tamu_fcor.gpkg` | 58 TAMU FCOR basemap layers (the data behind Aggie Map) | 25 MB |
| `data/raw/tamu_docs/*.pdf` | TAMU design standard, energy plan, CHP case study, sustainability plan | 26 MB |

The pack is built with `./make_data_zip.sh`. Small inputs are kept in git:
- the TMY weather file, `data/raw/weather/`
- the gas-plant (CHP) generation history, `data/raw/eia/tamu_cup_58151_annual.csv`

If `data/raw/tamu_fcor.gpkg` is missing, `run_all.sh` downloads it again (`scripts/01_fetch_tamu_layers.py`,
needs internet). The raw StratMap tiles are only needed to rebuild the merged 2025 LAZ. Download them
from [TNRIS DataHub](https://data.geographic.texas.gov/): StratMap 2025 50 cm Little/Middle/Lower Brazos,
projects 3096223 and 3096301, put them in `data/raw/lidar_2025/tiles/` and run `scripts/merge_lidar_2025.py`.

---

## Seeing the results

The main outputs, all committed so they can be browsed without running anything:

| What | File |
|---|---|
| Screening overview map | `outputs/step1_screening_map.png` |
| **Site inventory** (open in QGIS): layers `roofs`, `open_land`, `parking_lots`, `parking_canopies` | `outputs/2025/inventory.gpkg` (and `outputs/2017/…`) |
| One row per roof / lot / tract, with every attribute | `outputs/<v>/roofs.csv`, `parking_lots.csv`, `open_land.csv` |
| **One PVWatts system per row**, with shading tables | `outputs/<v>/roof_sections.csv`, `parking_sections.csv` |
| Annual energy per section; 8760 h output by land type | `outputs/<v>/energy_sections.csv`, `energy_hourly_mw.csv` |
| PV vs campus load hour by hour (no storage) | `outputs/<v>/campus_balance.csv` |
| Design sweeps: figures and best design per limit | `outputs/design_sweeps/fig_*.png`, `best_designs.csv`, `inventory_effect_2025.csv` |
| **Portfolios**: summary, site lists, map | `outputs/<v>/portfolios/summary.csv`, `sites_*.csv`, `fig_portfolio_maps.png` |
| QA: footprint vs LiDAR fit, imagery review sheet | `outputs/<v>/qa/roof_qa_auto.csv`, `roof_review_sheet.csv` (the review PDF is regenerated by step 06) |
| 2017 vs 2025, building by building | `outputs/compare_2017_vs_2025.csv` |

To inspect a single roof (imagery, height, roughness, tilt, usable area):
`./run.sh scripts/qa_roof_chip.py out.png R0002 R0012 --vintage 2025`

### Headline numbers (2025 LiDAR, FY2026 campus use 650 GWh)
| | MWdc | GWh/yr | % of campus |
|---|---|---|---|
| Roofs (+ garage-top canopies) | 65.6 | 90.9 | 14 % |
| Parking carports (stall-row canopies) | 42.5 | 60.3 | 9 % |
| Open land (upper bound; fixed 25° / tracker) | 83 / 58 | 122 / 100 | 19 / 15 % |
| Portfolio A, 10 % with no new land | 49 | 65 | 10 % |
| Portfolio B, 10 % at least cost | 40 | 65 | 10 % (38 ha of open land, incl. Polo Fields) |
| Portfolio D, grid-limited (export ≤ 5 %) | 106 | 163 | 25 % |

Costs are benchmarked against public cost data (cost model v2 below; `config/sam_defaults.json` → `costs`;
sources in `Team4_Cost_Basis.xlsx`).

---

## Interactive explorer (`webapp/`)
A local web page on top of the inventory (`./serve.sh`, then open http://localhost:8000). It has no
external dependencies: Leaflet and Chart.js are vendored, and the basemap is our own GeoTIFF.
- **Target slider:** PV output as a % of FY2026 campus use (5 %, the 10 % target, up to the maximum
  reachable with the current settings).
- **Three strategies:**
  - *Least land*: roofs, then garages, parking, open land; densest design per site
  - *Least cost*: cheapest kWh first
  - *Optimal*: cheapest kWh with open land priced ($/acre, editable) and export to ERCOT capped
    (5 %, editable)
- **Map** on the 30 cm imagery: rooftops, garage tops, parking canopies and open land in different
  colours. Selected sites are filled; click any site for its design options, kWdc, MWh/yr and ¢/kWh.
- **Live numbers:** energy, MWdc, new land, capex, LCOE (and with 30 % ITC), payback; bars by land type
  (energy, MWdc, area, capex, sites); average summer / winter day of PV vs campus load minus CHP,
  with on-campus use and export; selected-site table with CSV download.
- **Toggles:** LiDAR year, campus-use scenario, land types, Polo Fields, east-west roofs, fixed / tracker,
  $/W per land type.
- **Ask Claude** (when served by `harness/web_server.py`): type a request the slider cannot express; Claude's
  portfolio is drawn with the same map, numbers and table. See [Asking from the web page](#asking-from-the-web-page).

`webapp/model.js` re-implements `11_portfolios.py`, and its results match the Python portfolios. Data:
`scripts/12_build_webapp.py` writes `webapp/data/`, which is not in git and is rebuilt by `run_all.sh` / `run_all.py`.
Settings can go in the URL, e.g. `http://localhost:8000/#strategy=optimal&target=20&vintage=2017`.

## Claude harness (`harness/`)
An MCP server, `solar-repo`, lets Claude plan portfolios from a plain-language request ("10 % without open
land, only sites over 300 kWdc, export under 5 %"). The slider stays the default; this answers requests the
slider's settings cannot express.

| Tool | What it does |
|---|---|
| `campus_context` | campus use, targets, costs, site counts, design names, data paths |
| `query_sites` / `get_site` | candidates filtered and sorted by energy, cost, size, height, age, distance |
| `run_strategy` | the slider's portfolios (least land / least cost / optimal) as baselines |
| `evaluate_portfolio` | score any set of (site, design, fraction) |
| `submit_portfolio` | the answer: writes `webapp/data/claude_selection.json` (and `claude_history/`) for the web app |

`harness/solar_model.py` ports `webapp/model.js` and reuses `scripts/costs.py`, so Claude's numbers equal the
page's. Its tests check that it reproduces the pipeline's A / B / B1 / B0 portfolios for both vintages, and run
every tool over stdio: `python -m pytest harness/tests -q`. Claude may also write helper scripts in
`harness/scratch/` (not in git) and score their output with `evaluate_portfolio`.

Set it up once per machine, in Claude Code, with the `solar` env's Python:
```bash
pip install "mcp>=2.3"     # in the solar env (already in environment.yml)
claude mcp add solar-repo -- <path to envs/solar/python> <path to repo>/harness/mcp_server.py
claude mcp list            # solar-repo: ✔ Connected
```
### Asking from the web page
`harness/web_server.py` serves the explorer (like `./serve.sh`) and adds an **Ask Claude** box:
```bash
<path to envs/solar/python> harness/web_server.py --model sonnet     # http://localhost:8000
```
The slider stays the default. *Plan with Claude* runs Claude Code non-interactively (`claude -p`, your
Claude login and usage) with only `solar-repo` attached, and lists each tool call while it works (the button
cancels). Claude's portfolio then replaces the slider portfolio on the map, tiles, charts and table, with its
explanation; *Back to slider* returns. *Show last suggestion* (or `#claude=last` in the URL) reopens the
last one. Claude may read the repo and write and run Python scripts in `harness/scratch/` only. Options:
`--model` (default: your Claude Code default), `--budget` (USD per request, default 2), `--port`, `--claude`
(path to `claude`; otherwise PATH, then the VS Code extension's copy). It listens on 127.0.0.1 only and runs
one request at a time. A request typically takes 1-3 minutes and $0.50-1 with Sonnet.

### Asking from Claude Code
Ask in Claude Code, e.g. *"Using solar-repo, supply 10 % of campus use without open land, only sites of
at least 300 kWdc, cheapest first, export under 5 %; submit it."* Non-interactive:
`claude -p "<request>" --allowedTools mcp__solar-repo`. A test run of that request (Sonnet, 16 turns,
about 2 min, $0.69) gave 76 sites at 15.50 ¢/kWh, vs 104 sites at 15.41 ¢/kWh for the slider's
least cost without open land.

## Pipeline

| Step | Script | What it does | Main output |
|---|---|---|---|
| 01 | `01_fetch_tamu_layers.py` | Downloads all 58 TAMU FCOR basemap layers for the tile. The server is flaky with no paging, so it fetches by object ID with retries; re-runs fetch only incomplete layers. | `data/raw/tamu_fcor.gpkg` |
| 02 | `02_screen_footprints.py` | Screens TAMU University Buildings: ownership, type, open-air venues, construction, ≥ 500 m², in the tile. Builds open land as Main Campus minus buildings, pavement, parking and water. | `data/interim/inventory_step1.gpkg`, `outputs/step1_roofs_vs_v2.csv` |
| — | `merge_lidar_2025.py` | (once) merges and crops the StratMap tiles | `merged_tamu_2025.laz` |
| 03 | `03_lidar_rasters.py --vintage v` | LiDAR → 0.5 m DTM, DSM (all returns), DSM (last returns), DSM (building class, 2025) | `data/interim/lidar_<v>/*.tif` |
| 04 | `04_roof_geometry.py --vintage v` | Per roof: plane fit → tilt, aspect and roughness; flat and pitched segments; obstacles (> 0.3 m off the local roof); 1.2 m edge setback; usable mask. Open land: canopy and slope. | `data/interim/<v>/inventory_step2.gpkg` |
| 05 | `05_shading.py --vintage v` | 36-direction horizons (buildings + trees) plus TMY → annual shade loss per m²; cells losing > 20 % dropped. Writes PVWatts `shading_azal` / `shading_diff`, mount type and cost drivers. | `outputs/<v>/inventory.gpkg`, `roofs.csv`, `roof_sections.csv`, `open_land.csv` |
| 06 | `06_qa_imagery.py --vintage v` | Footprint vs LiDAR overlap (IoU) and offset; imagery review pack | `outputs/<v>/qa/` |
| 07 | `07_parking.py --vintage v` | Carport canopies over the painted stall rows (TAMU Parking Line); trees removed; shading from canopy height | `outputs/<v>/parking_lots.csv`, `parking_sections.csv` |
| 08 | `08_pysam_batch.py --vintage v` | PVWatts v8 for every section and tract, each with its own shading | `outputs/<v>/energy_sections.csv`, `energy_hourly_mw.csv` |
| 09 | `09_campus_balance.py --vintage v` | PV vs (campus load − CHP) hour by hour, FY2026 low / central / high | `outputs/<v>/campus_balance.csv` |
| — | `compare_vintages.py` | 2017 vs 2025 per roof | `outputs/compare_2017_vs_2025.csv` |
| 10 | `10_design_sweeps.py`, `plot_design_sweeps.py` | Roof tilt, GCR and east-west racks; carport tilt and azimuth; fixed vs tracker GCR; DC/AC at fixed AC; practical envelope flagged | `outputs/design_sweeps/` |
| 12 | `12_build_webapp.py` | data for the interactive explorer (basemap, sites, design options, hourly profiles) | `webapp/data/` |
| 11 | `11_portfolios.py --vintage v`, `plot_portfolios.py` | Portfolios: A least land, B least cost (B1 without Polo Fields, B0 no open land), C maximum output (C0 built land), D grid-limited. Targets 5 % and 10 %. Open-land policy screen; LCOE, payback, 30 % tax credit; on-campus use vs export. | `outputs/<v>/portfolios/` |

Shared helpers: `scripts/vintage.py` (vintage folders), `config/lidar_vintages.json`, `config/sam_defaults.json`.

## Two LiDAR vintages, kept separate
| Vintage | Source | Flown | Density | Classes | File |
|---|---|---|---|---|---|
| **2017** | USGS 3DEP | 2017-01-08 | 4.1 pts/m² | ground / unclassified only | `tamu_land_resources/laz/merged_tamu.laz` |
| **2025** | TNRIS StratMap 50 cm | 2025-01-13 | 6.7 pts/m² | ground, vegetation, **building (6)**, noise, wire | `tamu_land_resources/laz/merged_tamu_2025.laz` |

Steps 03–09 and 11 take `--vintage 2017|2025` and write only to `data/interim/lidar_<v>/`,
`data/interim/<v>/` and `outputs/<v>/`.

## Mount types and cost drivers
| Archetype | Where | Mount / structure | Cost key |
|---|---|---|---|
| `roof_flat_rack` | flat roofs | ballasted 10° rows (east-west 5° as the land-limited option), no penetrations | roof |
| `roof_flush_pitch` | pitched faces facing E through S to W, 10–45° | flush rails at the face's tilt and azimuth | roof |
| `garage_top_canopy` | garage top decks | elevated steel canopy (the deck stays in use); structural review | carport |
| `carport` | surface lots, over the stall rows (aisles open) | steel T-canopies, 7°, 0.18 kW per m² of canopy | carport |
| `ground_fixed` / `ground_tracker` | open land | driven piles, fencing, site prep | ground |

### Cost model v2 (`scripts/costs.py`, mirrored in `webapp/model.js`)
`capex = kWdc × 1000 × base $/W × size factor + adders`, in 2026 $ before incentives. Base $/W and O&M were
benchmarked in Nov 2026 against DOE, Berkeley Lab, SEIA and NREL figures and against built programs (San Antonio,
University of Michigan, Massachusetts canopies); the sources and a low and a high set are in `Team4_Cost_Basis.xlsx`
and in `costs._evidence`. The adders are engineering allowances, not individually sourced. With them the all-in
$/W of roofs, parking canopies and open land falls inside the range of real projects. Edit them in
`config/sam_defaults.json` → `costs.model` or live on the web page.

| Component | Applies to | Default | Driven by |
|---|---|---|---|
| Base $/Wdc | all | roof 2.05, carport/garage 2.80, ground fixed 1.45, tracker 1.60 (low set 1.85 / 2.40 / 1.30 / 1.42, high set 2.25 / 3.30 / 1.70 / 1.85) | mount type |
| Size factor `(kWdc/ref)^-0.10`, clipped 0.85–1.6 | all | ref: roof and carport 500 kW, garage 1 MW, ground 5 MW | site kWdc |
| Height / crane | roofs, garages | +$0.005/W per m above 12 m | `height_m` |
| Re-roof remove-and-reinstall | roofs | +$0.20/W if building ≥ 20 yr | building age (roof-age proxy) |
| Garage structure | garage tops | +$0.30/W | type |
| Interconnection | parking, open land | < 250 kW: $50k LV tie; else $150k transformer/switchgear + $400/m MV ductbank | kWdc, `dist_substation_m` |
| Site prep and fencing | open land | $4/m² of land | land area |
| Per-site project cost | every site | $25k (design, permits, interconnection study, commissioning) | number of sites: favours fewer, larger sites |

**Number of sites.** *Least land* takes sites largest-energy first within each land type, which gives the
minimum number of buildings for a target (71 roofs for 10 %, vs 104 sites cheapest-first and 149 by kWh/m²).
*Least cost* and *Optimal* favour fewer sites through the per-site project cost and the size factor.
`config/sam_defaults.json` → `portfolio.min_site_kwdc` (and the page's Assumptions panel) drops roofs,
garages and lots below a minimum project size; the default 0 keeps all.

O&M is per kW by mount type: roofs and canopies 30, ground fixed 15, tracker 17 $/kWdc-yr.
`LCOE = (capex × CRF + O&M) / (kWh × 0.956)`, with CRF 0.0782 (6 %, 25 yr). The 30 % ITC figures are a
sensitivity only: under the 2025 budget law, a project that had not begun construction by 4 Jul 2026 earns the
credit only if it is in service by 31 Dec 2027.

**2025 results with these costs** (`outputs/2025/portfolios/summary.csv`; no tax credit, 6 %, 25 yr):

| Portfolio (10 % of campus use, 65 GWh/yr) | Sites | Capex $M | LCOE ¢/kWh | Payback at 10 ¢/kWh, yr |
|---|---|---|---|---|
| A least land | 71 | 105.4 | 15.6 | 21.0 |
| B least cost | 4 | 59.1 | 8.5 | 10.1 |
| B1 least cost, without Polo Fields | 13 | 69.7 | 9.8 | 11.9 |
| B0 least cost, no open land | 104 | 104.6 | 15.4 | 20.5 |
| C maximum output, all sites (304 GWh/yr) | 408 | 497.1 | 15.1 | 19.6 |
| D grid-limited, export ≤ 5 % (163 GWh/yr) | 74 | 192.5 | 11.0 | 13.6 |

Compared with the v2 placeholders, roof-heavy portfolios (A, B0, C0) cost 1.5–1.8 ¢/kWh more and pay back
3–3.5 years later (roof base 1.90 → 2.05 $/W, roof and canopy O&M 18–20 → 30 $/kWdc-yr); open-land portfolios
(B, B1) are unchanged, so the gap between open land and roofs widens.

## Feeding PySAM (PVWatts v8)
One row of `outputs/<v>/roof_sections.csv` (or `parking_sections.csv`) is one PVWatts system:
- `system_capacity = system_capacity_kw`, plus `tilt`, `azimuth`, `gcr`, `array_type`
- `losses = 11.42` (the PVWatts defaults without the generic 3 % shading)
- `shading_en_azal = 1`, `shading_azal = json.loads(shading_azal)`, `shading_en_diff = 1`, `shading_diff`

**PySAM 7 silently ignores shading tables unless the `shading_en_*` flags are set.**
Roof racks: PVWatts "roof mount" has no row-to-row shading, so `08` applies a derate from open-rack runs.
Canopies are modelled as continuous planes. Sections ending in `-E01` are estimates for roofs the
vintage does not show.

## Campus electricity (basis for the targets)
| | Purchased (grid + Samson PPA) | CHP (EIA-923, plant 58151) | Total |
|---|---|---|---|
| FY2019 | ~339 GWh (from the GHG inventory) | 186 | ~525 |
| FY2022 | 446 GWh (AASHE STARS "imported") | 107 | ~553 |
| FY2023 | 486 GWh (Tex. Gov. Code 2265) | 125 | ~611 |
| FY2026 est. | | 134 (2025 level) | 611 / **650** / 686 |

The proposal's "486 GWh campus use" is purchased electricity only. CHP output has roughly halved since 2012–16 (~240 GWh/yr).

## Known limits
- **LiDAR dates:** the 2017 LiDAR (not 2019, as the progress report says) misses 21 roofs built since then; the 2025 run estimates 11 roofs with no building points.
- **Tree shading:** both surveys are leaf-off (January), so deciduous tree shading is under-estimated. Live oaks are evergreen.
- **Open land:** an upper bound. The policy screen removes parks, rec fields, golf, gardens and research farmland, but not future building sites, which no public layer shows.
- **Costs:** base $/W and O&M are public benchmarks, not quotes, and the site adders are allowances checked only in total. There is also no public hourly campus load, so the load shape is a flat or cooling-driven proxy calibrated to annual totals.
