# КРИЗА / KRIZA

Система за прогнозиране и анализ на жизнената среда при кризи от различен характер.
Multi-agent early-warning, risk and evacuation-control system for the 151 Bulgarian critical-infrastructure sites in `data/sites.json`.

Decision support only. Agents propose; the operator declares crises and approves evacuations.

## Run

```bash
ollama pull llama3.1:8b          # optional; without Ollama agents use rule-based text
./run.sh                         # live Copernicus feeds  -> http://127.0.0.1:8080
KRIZA_MODE=sim ./run.sh          # offline, synthetic feeds
python tests/smoke.py && python tests/test_ground_casualty.py && python tests/test_satellite.py && python tests/test_tracking.py && python tests/test_parsers.py
```

Python 3.11+. Settings: `config.toml` (cycle, thresholds, Ollama model, CDSE credentials). `run.sh` creates it from `config.example.toml` on first start. It is git-ignored: keep your keys there or in environment variables, never in `config.example.toml`.

Docs: [User guide](docs/USAGE.md) · [Design review](docs/DESIGN.md) · [Presentation](docs/presentation/KRIZA-presentation.md)

## Agents (local, in-process, talk over a message bus)

| # | Agent | Listens to | Does |
|---|-------|-----------|------|
| 1 | Observer | `ground.ready`, `sat.request`, `scenario.changed` | Pulls GloFAS, CAMS, weather, EMSC quakes and VIIRS/MODIS fire hotspots; routine Sentinel-1/2/5P sweep; on-demand Sentinel products for elevated sites |
| 2 | Hazard analyst | `obs.ready`, `sat.ready`, `scenario.changed`, `ground.changed` | 9 hazard indices per site for now / 24 h / 72 h, each tagged with the source that set it; satellite and ground evidence raise the "now" value |
| 3 | Risk assessor | `hazard.ready` | Risk = hazard × sector vulnerability × criticality + cascading dependencies; tasks the Observer for satellite data |
| 4 | Early warning | `risk.ready` | Raises/updates/clears flags, including forecast-only flags; proposes a crisis when risk is red *now* |
| 5 | Evacuation controller | `crisis.declared`, `evac.command`, `risk.ready` | Zone, settlements, shelters (never downwind of a release), waves, progress, pause/resume, zone expansion, return |
| 6 | Service continuity | `risk.ready` | Sector status, backup sites, dependants, restoration priority, actions |
| 7 | Coordinator | everything | Schedules cycles, situation report, operator decisions, Q&A |
| 8 | Ground data | `tick`, `ground.push` | In-situ feeds (citizen PM sensors, airport METAR) plus readings pushed by sensors, institutions, citizens |
| 10 | Evacuation tracking | `tracking.fix`, `tracking.assign` | Live GNSS (Galileo/GPS) positions of vehicles and teams: loading / en route with ETA / at shelter / silent / stopped in danger zone; tracked arrivals add to the evacuated count |
| 9 | Casualty estimator | `risk.ready`, `crisis.*`, `evac.*` | Possible fatalities/injured per crisis for three courses of action; what-if for any site |
| 11 | Road traffic | `tick`, `evac.plan`, `evac.update`, `traffic.refresh`, `scenario.changed` | TomTom incidents across Bulgaria (+ optional NAP DATEX II); closures become `road_closed` readings so plans re-route; live speed and traffic ETA on every evacuation route |

Each agent has its own LLM role prompt (Ollama). LLM is used for bulletins, briefings, explanations and Q&A; scoring is deterministic.

## Flow

`tick → ground.ready → obs.ready → hazard.ready → risk.ready → flags / continuity → crisis.proposed → [operator] crisis.declared → evac.plan → [operator] approve → evac.update`

## Satellite / Copernicus data

Forecasts give lead time; satellites confirm that a hazard has started and show where. KRIZA uses both, and every risk driver records which source set its value, so a flag can say "confirmed by Sentinel-1".

| Product | What KRIZA computes | Hazard it raises | Needs |
|---|---|---|---|
| **Sentinel-1 SAR** (C-band radar) | Share of open water in a ~3 km box (VV below about −18 dB), latest pass vs. median of the previous 36 days. Works through cloud and at night | flood (now) | CDSE OAuth client |
| **Sentinel-2 MSI** (optical) | NDWI water share and NBR burn index, latest clear view vs. previous 30 days | flood, wildfire (burn scar) | CDSE OAuth client |
| **Sentinel-5P TROPOMI** | SO2 column over refineries, power plants, defence and nuclear sites vs. the previous 15 days | technological accident, air | CDSE OAuth client |
| **VIIRS / MODIS** via NASA FIRMS | Active-fire hotspots within 5 km of a site, last 48 h | wildfire (now, 24 h, 72 h) | FIRMS MAP_KEY |
| **CDSE catalogue** | Latest Sentinel-1/2 acquisitions per site with cloud cover | – (shows what was imaged) | none |
| **Satellite images** (Process API) | Before/after PNGs of a 6.7 km square per site: Sentinel-2 true colour, Sentinel-2 SWIR, Sentinel-1 radar. Viewer with slider and map overlay | – (for the operator's eyes) | CDSE OAuth client |
| **GloFAS** (Copernicus EMS) | River discharge, 92-day baseline and 7-day forecast | flood | none |
| **CAMS** (Copernicus Atmosphere) | European AQI now and 72 h | air | none |
| Weather (ECMWF-based, Open-Meteo) | Rain, snow, wind, heat, fire weather 72 h | several | none |
| Map: **Sentinel-2 cloudless 2024** (EOX) | Satellite basemap | – | none (non-commercial use) |
| Map: **EFFIS fire danger** (Copernicus EMS) | Fire Weather Index overlay | – | none |
| Map: Sentinel Hub WMS (optional) | Your own CDSE layers, e.g. true colour, NDWI | – | `cdse.wms_instance` |

How the Observer schedules satellite work:

- **Routine sweep:** each cycle it refreshes the `sweep_per_cycle` least recently observed sites in `sweep_sectors` (default 2 sites, dams, hydro, nuclear, gas/oil, thermal).
- **On demand:** when a site reaches orange or red, the Risk agent asks for fresh products (at most once per 6 h per site); the operator can also press **Request Fresh Satellite Data**.
- **Fire hotspots:** pulled every cycle for all of Bulgaria.
- Evidence older than 7 days counts half, older than 14 days not at all.

Each Statistical API product is one request per site. Check the request and processing-unit quota of your CDSE account before raising `sweep_per_cycle`.

A failed live feed is shown as failed and the site is marked "missing inputs"; it is never replaced with synthetic data.

## Energy site data

`tools/import_power_plants.py` corrects coordinates and attaches capacity and reservoir volume from open databases, through a curated match table:

| Source | Used for |
|---|---|
| JRC hydro power plant database (GitHub, energy-modelling-toolkit/hydro-power-database), Bulgarian extract in `data/sources/jrc_hydro_BG.csv` | Belmeken–Sestrimo–Chaira, Dospat–Vacha, Batak and Dolna Arda cascades; Kardzhali, Ivaylovgrad, Beli Iskar dams; Iskar reservoir volume (via Pasarel HPP) |
| WRI Global Power Plant Database (GitHub), extract in `data/sources/wri_gppd_BG.csv` | Kozloduy NPP, Maritsa Iztok 2 and 3, AES Galabovo, Brikel, Bobov Dol |
| JRC-PPDB-OPEN (Zenodo record 3574566) | Supported by the importer (`--jrc-ppdb`), not yet applied: Zenodo was not reachable from the build environment |

13 sites are now `"geo": "verified"`. Dams move only when the power station sits at the dam (≤ 3 km). Reservoir volume sets the dam-break zone: 8 + 6·log10(volume in Mm³) km, between 10 and 30 km (a planning heuristic). TPP Varna, TPP Sofia, TPP Sofia Iztok and the Dospat–Vacha dams have no match yet.

## Ground (in-situ) data

| Category from the ground-data table | In KRIZA |
|---|---|
| Meteorological | Live: airport METAR (wind gust, temperature). Push: `rain_1h`, `wind_gust`, `air_temp` |
| Hydrological | Push: `river_level` (% of the station's flood stage). No open NIMH API was found |
| Air quality | Live: sensor.community citizen PM sensors (median per 0.1° cell). Push: `pm25`, `pm10` |
| Radiation | Push: `radiation` (µSv/h). Water quality is not covered |
| Soil / slope stability | Push: `ground_motion` (mm/day) → new `landslide` hazard |
| Seismic | Live: EMSC |
| IoT sensor networks, detectors, structural monitoring | Push from the gateway: `fire_detect`, `flood_detect`, `structural` |
| Citizens / voluntary reporting | Push: `citizen_report` (counts half until a sensor confirms) |
| Roads / traffic | Live: TomTom incidents and flow (agent 11, needs a free key). Push: `road_closed` → evacuation routes crossing it are flagged; **Re-plan** avoids them. Push: `traffic_event` with a `hazard` (flooded/iced road) |
| Utilities / power | Push: `power_outage` (shown on map and list only; no effect on scores yet) |
| Population and vulnerability | `elderly` share per town → priority-transport count and casualty weighting |
| Operational resources | Push: `shelter_capacity` (overrides the 8 % assumption for the nearest town) |
| Cameras, GB-SAR, property/insurance, hospital and school registers | Not covered |

```bash
curl -X POST localhost:8080/api/ground -H 'Content-Type: application/json' \
  -d '{"type":"radiation","lat":43.746,"lon":23.771,"value":0.42,"source":"AYAR","station":"KZ-1"}'
```

Types, thresholds, influence radius and expiry are in `app/ground.py`.

## Road traffic

Agent 11 reads the **TomTom Traffic API** (free key at developer.tomtom.com: 2 500 requests and 50 000 map tiles per day).

| What | How | Effect |
|---|---|---|
| Incidents across Bulgaria | Incident Details v5, ~40 tiles of ≤10 000 km², every 3 h (`traffic.sweep_minutes`) | Listed in **Traffic**, drawn on the map (octagon) |
| Road closures | iconCategory 8, or `roadClosure` on a flow segment | `road_closed` ground readings every ~2 km of the closed road → the Evacuation controller counts blocked routes → **Re-plan** avoids them. Removed when the closure is gone |
| Flooded / iced road, wind | iconCategory 11 / 5 / 10 | `traffic_event` reading → flood / snow / wind hazard at weight 0.4 (weak evidence) |
| Evacuation routes | Flow Segment Data v4 at two points of each route (settlement exit, main road), every 15 min for real plans, cached 10 min | Route state free / slow / jam / closed, traffic ETA, plan-log entry when a route jams or closes, colour on the map |
| Traffic layer | TomTom raster flow + incident tiles through `/api/traffic/tile/...` (key stays on the server) | Layer switch on the map |

Optional: the Bulgarian National Access Point (sipbg.gov.bg, DATEX II) after registration: set `[nap] url` and key. The DATEX II parser is tested only on a sample document, not on the live feed.

Exercise plans and `mode=sim` use simulated flow (exits of settlements being evacuated slow down) and scenario road events (e.g. a flooded and a closed road for the Iskar flood). No TomTom requests are spent on exercises.

## Casualty estimation

For every proposed or active crisis: fatalities (low–expected–high) and injured for **no action**, **current state** (actual warning time and people already evacuated) and **plan completed**. Any site: drawer → **Casualty what-if**.

| Hazard | Method | Basis |
|---|---|---|
| Earthquake | PAGER empirical model (Jaiswal & Wald, USGS OFR 2009-1136), Romania parameters θ=17.50 β=0.24 – Bulgaria is in the same regional group | published |
| Flood at a dam / hydro site | Graham 1999 (USBR DSO-99-06): severity × warning time | published |
| Flood elsewhere | Jonkman et al. 2008 "remaining zone" depth function; depth is assumed from the hazard index and the two parameters still need checking against the paper | published, unverified parameters |
| Radiological (nuclear sites) | Count of people still in the zone only; no deaths are modelled | exposure |
| Wildfire, industrial accident, landslide | Placeholder rates | assumption |
| Wind, snow, temperature, air | No model | – |

Injury counts are fixed multiples of fatalities and are assumptions for every hazard. All rates are in `app/casualty.py`.

## Exercise mode

Tab "Учение/Exercise" or any site's drawer: inject a hazard in three stages (forecast → imminent → occurring).
Everything produced under a scenario is tagged EX. Exercise evacuations progress automatically; real ones take operator-entered counts.

## Limits

- Vehicle tracking was tested with simulated Traccar/OsmAnd and JSON requests, not with a real phone; the newer Traccar Client JSON format is handled as documented by Traccar but unverified.
- Satellite thresholds (−18 dB water, NDWI 0.2, dNBR, SO2 anomaly) are screening heuristics, not validated against Bulgarian events. The Sentinel-1/2/5P requests, the image rendering (Process API), FIRMS, the EFFIS layer and the Sentinel Hub WMS layers were built from documentation and not run against the live services; only the parsers are tested offline.
- Casualty figures are order-of-magnitude planning numbers. The zone is a circle around the site: there is no flood-wave direction, depth map, building stock or time of day, so an upstream town counts the same as a downstream one.
- Ground thresholds are generic defaults, and the two live ground feeds were not reachable from the build environment (untested).
- The 24 % elderly share is a placeholder, not NSI data.
- Traffic: built from the TomTom documentation and tested with documented response shapes and in simulation, not yet against the live API. Evacuation routes are still straight lines: flow is read on the major road nearest to two points of each line, not along a computed road route. The NAP DATEX II parser is untested on the live feed.
- Hazard formulas and thresholds in `app/model.py` are screening heuristics. Calibrate them against historical events before operational use.
- Site coordinates are approximate (town/facility level). 32 sites are marked `"geo": "unverified"` in `data/sites.json` — fix those first.
- Settlement populations are rounded; shelter capacity is assumed at 8 % of a host town's population; routes are straight-line × 1.3, not road routing.
- Radiological/chemical releases have no open sensor feed: `tech` hazard comes from natural-hazard coupling, scenarios or a manual declaration.
- Map tiles need internet (OpenStreetMap). Leaflet is vendored.
