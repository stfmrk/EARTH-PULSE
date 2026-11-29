# KRIZA – how to work with it

## 1. Start

```bash
cd kriza
./run.sh                      # live Copernicus feeds
KRIZA_MODE=sim ./run.sh       # offline demo, synthetic feeds
PORT=9000 ./run.sh            # other port (default 8080)
```

Open `http://127.0.0.1:8080`. Requires Python 3.11+.

Optional local LLM:

```bash
ollama serve
ollama pull llama3.1:8b
```

Without Ollama everything still works; AI buttons return rule-based text.

First check after start: **Agents → Data Feeds**. A feed marked with a red "!" is failing; affected sites show "Missing inputs".

## 2. Screen layout

| Area | What it shows |
|---|---|
| Top bar | Exercise badge, mode and last cycle, **Run Cycle**, BG/EN |
| Sidebar | Overview, Satellite, Flags, Evacuation, Traffic, Continuity, Ground Data, Agents, Exercise, Ask (with counts) |
| Content column | The selected section |
| Map | All 151 sites, crisis zones, evacuation routes, satellite detections, fire hotspots, road incidents, legend; layer button (top right) |
| Site panel (right) | Opens when you click a site or a row; **×** closes it |

The interface follows the system light or dark appearance.

**The three-number strip** next to every site is risk now · within 24 h · within 72 h (0–100). A low first number with a high last number means it has not happened yet and you have lead time.

Map markers use shape as well as colour:

| Marker | Level |
|---|---|
| Small dot | low |
| Circle | yellow (≥ 25) |
| Diamond | orange (≥ 50) |
| Circle with "!" | red (≥ 75) |
| Dashed, hollow version | that level is in the forecast only |
| Square | ground reading above threshold, or a reported road closure |
| Octagon | road incident from traffic data; red with a bar = closed road |

- Purple ring = a satellite has detected the hazard at that site. Purple triangle = active-fire hotspot (VIIRS/MODIS).
- Red circle = crisis zone. Dashed circle = exercise scenario.
- Blue lines = settlement → shelter routes; orange = slow traffic, red = jammed, red dotted = closed. Dotted thick line = plume direction (radiological/chemical only).

Buttons that are hard to take back (Declare Crisis, Close Crisis, Cancel Plan, Remove All Scenarios) ask for a second click within 4 seconds.

## 3. Satellite data

Purple always means "seen by a satellite". You meet it in four places:

| Where | What you see |
|---|---|
| **Overview → Satellite Picture** | Status of Sentinel-1, Sentinel-2, Sentinel-5P and VIIRS/MODIS, sites observed, and the three strongest satellite detections |
| **Satellite** section | Every detection, the full product list with what each measures and which hazard it informs, active fires of the last 48 h, the latest Sentinel-1/2 acquisitions with cloud cover |
| **Flags and site rows** | A chip with the source that drives the risk, e.g. `Sentinel-1`, `GloFAS`, `CAMS`. Purple chip = satellite. A flag text ending "confirmed by Sentinel-1" means the satellite saw it |
| **Site panel → Satellite Evidence** | What the satellite saw (e.g. water extent 32% → 78%), time series against the baseline (dashed), recent scenes, nearby hotspots |

How to read it:

- **Forecast flag, no satellite chip:** expected, not yet happening. Use the lead time.
- **Satellite chip on a "now" flag:** observed. Treat it as confirmed.
- **Sentinel-2 marked "cloud-covered":** the optical satellite cannot see the ground; rely on Sentinel-1 radar for water.
- **Observed "26 h ago":** satellites pass every few days; check the age before acting.

### Viewing the satellite images

Open a site → **Satellite Images** (under Satellite Evidence):

1. Pick the product: **true colour** (what the eye sees), **SWIR (fire)** (sees through smoke: burn scars dark red-brown, active fire bright orange), **radar** (Sentinel-1, sees through cloud and at night: water is black). The panel opens on the product that fits the site's hazard.
2. Drag across the image to compare **Before** (clearest scene 14–60 days ago) and **After** (newest scene of the last 12 days). Each side shows its date and cloud cover.
3. **Show on Map** lays the image over the map at its true position; press again to hide it. **Full Size** opens the PNG. **Refresh Images** fetches again.

**Satellite → Images of Satellite Detections** shows a thumbnail for each site where a satellite found something (up to six, two per hazard type). The overview shows the first three under Satellite Picture. Click a thumbnail to open the site with that image.

Each image covers about 6.7 × 6.7 km around the site at 512 × 512 pixels (about 13 m per pixel). Sentinel-2 scenes with more than 40% cloud are skipped (`imagery.max_cloud`); the cloud figure is for the whole scene, so the patch around the site can still be cloudy. When a site turns orange or red, the system fetches its image in advance (`imagery.prefetch`). Images are kept in `data/imagery` and reused for 6 hours.

Live images need the same CDSE credentials as the Sentinel products; without them the panel says so. In simulation the images are synthetic and stamped "SIMULATION · not real imagery" on the picture itself.

Site panel buttons:

- **Request Fresh Satellite Data** – the Observer pulls Sentinel products for this site now.
- **Show Satellite Imagery** – switches the map to the Sentinel-2 cloudless mosaic and zooms in.
- **Open in Copernicus Browser ↗** – opens the site in Copernicus Browser for the latest scenes.

Map layers (button top right): base map or Sentinel-2 cloudless 2024; satellite detections, active fires, EFFIS fire danger, and your own Sentinel Hub layers if configured.

Setting up the satellite products (without this, only the catalogue, GloFAS and CAMS run; the Satellite section shows "not set up" with the reason):

1. Create a free account at dataspace.copernicus.eu, then an OAuth client in the Sentinel Hub dashboard (User settings). Put `client_id` and `client_secret` in `[cdse]`.
2. Get a free FIRMS MAP_KEY at firms.modaps.eosdis.nasa.gov/api/map_key and put it in `[firms]`.
3. Optional: create a Sentinel Hub configuration, put its ID in `cdse.wms_instance` and its layer IDs in `cdse.wms_layers`.

In simulation the satellites react to the exercise: "occurring" floods show water on Sentinel-1 (Sentinel-2 cloud-covered), wildfires show hotspots and a burn scar, industrial accidents show SO2 on Sentinel-5P. The forecast and imminent stages show nothing on satellite, as in reality.

### Your Copernicus quota

A Copernicus General user account gets 30,000 Sentinel Hub requests and 30,000 processing units per month (see the CDSE dashboard). **Satellite → Copernicus Quota This Month** shows what KRIZA has used and the projection for the month. At 80% (`cdse.budget_stop`) the routine sweep and image prefetch pause; buttons you press keep working until 100%. KRIZA counts its own requests; when Copernicus reports processing units in its replies they are used, otherwise they are estimated. The dashboard is authoritative.

Rough cost: a site panel image pair is 2 requests; the routine satellite check is up to 3 requests per site. With the defaults (2 sites every 30 minutes) that is about 9,000 requests a month.

## 4. Daily monitoring

1. The system runs a cycle every 30 minutes on its own. **Run Cycle** forces one now.
2. **Overview** → **Situation Report**. **AI Report** asks the coordinator agent for a longer version.
3. **Flags** lists every open flag. A dashed, hollow marker and the words "forecast ≤24 h / ≤72 h" mean an early warning.
4. Click a flag or a marker to open the site panel:
   - risk now / 24 h / 72 h
   - the 9 hazard indices per horizon
   - river discharge (dams, hydro, ports, nuclear)
   - risk history (red = now, dashed = forecast)
   - latest Sentinel-1/2 scenes for elevated sites
   - **AI Explanation** – why the score is what it is
5. **Continuity**: sector status, impacted sites in restoration order, backup sites, dependants, actions.

Flags clear themselves after two calm cycles.

## 5. When a crisis happens

A crisis is **proposed** automatically when a site is red *now*. Nothing moves until you decide.

1. **Overview** → **Operator Decisions** → **Declare Crisis** (click twice) or **Dismiss**.
   A dismissed crisis is not proposed again for 6 hours.
2. To declare one by hand: open a site → Simulation → pick the hazard → **Declare Crisis Here**.
3. The evacuation agent drafts a plan. Open **Evacuation**.

Zone radius by hazard:

| Hazard | Radius | Share of population moved |
|---|---|---|
| Radiological (nuclear site) | 30 km | 100 % |
| Technological (other site) | 7 km (research reactor 5 km) | 100 % |
| Flood (dam / hydro) | 20 km | 40 % |
| Flood (other site) | 8 km | 40 % |
| Wildfire | 10 km | 60 % |
| Landslide | 2 km | 5 % |
| Earthquake | 25 km | 20 % |
| Wind, snow, temperature, air | none | shelter-in-place advice only |

## 6. Controlling the evacuation

Each plan card shows people evacuated / total, radius, time remaining, public instructions, and a table of settlements with their shelters, distance, direction and travel time.

| Button | When | Effect |
|---|---|---|
| **Approve and Start** | awaiting approval | Starts wave 1 (inner half of the zone) |
| **Pause** / **Resume** | in progress | Stops / continues movement |
| **Expand zone to** + **Expand** | before completion | Recomputes the plan for a bigger radius, keeps progress already made |
| **Mark Complete** | in progress / paused | Closes movement by hand |
| **Cancel Plan** | before completion | Cancels the plan (click twice) |
| **Authorise Return** | completed | Starts the return phase |
| **Close Plan** | completed / returning / cancelled | Removes the card |
| **AI Briefing** | any time | Evacuation agent writes an operational briefing |
| **Re-plan** | a route crosses a reported road closure | Recomputes shelters and routes from current ground data, keeps progress |

Warnings on the card:

- **Shelter capacity shortfall** – more people than shelter places; the number is unassigned people.
- **Red zone exceeds the plan** – the agent suggests a wider radius; the value is pre-filled in the expand box.

Each settlement row also shows the priority-transport count (65+).

Progress:

- Real crisis: type the evacuated count per settlement in the table; totals and completion update from that.
- Exercise: people move automatically (wave 2 starts when wave 1 is 60 % done).

Finish: **Authorise Return** → **Close Plan** → **Close Crisis** (Overview).

## 7. Vehicle tracking (GNSS / Galileo)

Every bus, ambulance or team with a phone or tracker reports its position. KRIZA shows it on the map (blue square with an arrow; dashed = simulated, grey = no signal, red outline = alert) and in the plan card under **Vehicles (GNSS)**:

| State | Meaning |
|---|---|
| loading at X | within 2 km of a settlement in the plan |
| en route to Y · ~N min | between; ETA from distance × 1.3 and current speed (at least 20 km/h) |
| at shelter Y | within 3 km of a shelter town in the plan |
| no signal | no position for 10 minutes (`tracking.stale_min`) |
| stopped in the danger zone | inside the crisis zone, not at a settlement, under 3 km/h for 10 minutes; also written to the plan log |

A vehicle is assigned to the nearest active plan automatically; change it in **Unassigned Vehicles** or in the plan card.

**Counting people from tracking.** Set **on board** for a vehicle (or send `passengers` with its position). When a real vehicle goes from a settlement of the plan to one of its shelters with people on board, those people are added to the settlement's evacuated count and the plan log says "… arrived at … (GNSS)". Simulated vehicles never change the counts.

**Connecting a phone (Traccar Client, free, Android and iOS):**

1. Set a secret in `config.toml`: `[tracking] token = "choose-a-long-secret"`.
2. Start KRIZA so phones can reach it: `HOST=0.0.0.0 ./run.sh`. The phone must be on the same network as the computer, or the computer must be reachable from the internet (VPN, port forwarding or a tunnel).
3. In Traccar Client: **Device identifier** = the vehicle name, for example `BUS-12`; **Server URL** = `http://<computer-IP>:8080/api/tracking/osmand/<token>`; location accuracy high; frequency 30 s.
4. Start the service in the app. The vehicle appears within one report.

OsmAnd (Online tracking) works with the same URL. Any other tracker can POST JSON:

```bash
curl -X POST "$B/api/tracking?token=SECRET" -H 'Content-Type: application/json' \
  -d '{"id":"BUS-12","lat":43.77,"lon":23.73,"speed_kmh":42,"heading":180,"accuracy_m":4,"passengers":45,"kind":"bus","gnss":"GAL+GPS"}'
```

Galileo: phones and trackers with Galileo-capable receivers use it automatically together with GPS. KRIZA shows the constellation only if the device sends it (`gnss` field); Traccar Client does not.

Speed unit: Traccar Client and OsmAnd send knots by default (`tracking.osmand_speed_unit`). If speeds look wrong, change it to `kmh` or `ms`.

## 7a. Road traffic

**Traffic** (sidebar) shows:

- **Road Traffic** – number of incidents by type, feed status, and today's TomTom use (free tier: 2 500 requests, 50 000 map tiles per day). **Refresh** fetches now.
- **Evacuation Routes** – every route of an active plan: free / slow / jam / closed, the planning ETA, the ETA with current traffic, measured speed / free-flow speed at the settlement exit and on the main road, incidents on the route. Worst routes first.
- **Road Incidents** – accidents, closures, roadworks, jams, flooded or iced roads. The locate button flies the map there.

On the map: octagons are road incidents (red with a bar = closed road). Evacuation routes turn orange when slow and red when jammed or closed. With a TomTom key, the layer switch also offers **Traffic flow** and **Traffic incidents** tiles.

What the agents do with it:

- A closed road becomes **Road closed** ground readings. The plan card then says how many routes cross a closure; press **Re-plan** to send people to other shelters. When TomTom no longer reports the closure, the readings disappear.
- A flooded, iced or wind-blocked road counts as weak evidence (weight 0.4) for flood, snow or wind near it.
- When a route of a real plan jams or closes, the plan log says so.
- The situation report counts closed and jammed evacuation routes.

**Turn it on:** create a free key at developer.tomtom.com (My Dashboard → Keys), then in `config.toml`:

```toml
[traffic]
tomtom_key = "your-key"
```

or `export TOMTOM_API_KEY=your-key`, and restart. Requests per day: ~40 per country sweep × 8 sweeps + 2 per route every 15 min while a real plan runs (at most `flow_points` per refresh). Routine work pauses at 90 % of the daily limit; **Refresh** still works.

**Bulgarian NAP (optional):** register at sipbg.gov.bg, then set `[nap] url` (the DATEX II situation publication) and `key` with `key_header` or `key_param` as the NAP tells you. Untested against the live feed; check the **traffic_nap** line under Agents → Data Feeds.

Exercises never spend TomTom requests: routes of exercise plans get simulated speeds (exits of settlements being evacuated slow down), and an occurring scenario adds its own road events (e.g. Iskar flood: a flooded road and a closed road), marked SIM.

## 8. Ground data

**Ground Data** lists all current in-situ readings. Two feeds come in by themselves each cycle (citizen PM sensors, airport weather). Everything else is pushed.

From the dashboard: open a site → Ground Readings → choose type, enter value → **Add Reading**. For a citizen report the hazard is taken from the hazard selector under Simulation.

From a sensor gateway or script:

```bash
B=http://127.0.0.1:8080
# one reading
curl -X POST $B/api/ground -H 'Content-Type: application/json' \
  -d '{"type":"river_level","lat":42.45,"lon":23.58,"value":125,"source":"NIMH","station":"Iskar-1"}'
# several at once; site_id can replace lat/lon
curl -X POST $B/api/ground -H 'Content-Type: application/json' -d '[
  {"type":"road_closed","lat":42.39,"lon":23.70,"value":1,"source":"API","station":"II-82"},
  {"type":"citizen_report","site_id":"s007","value":0.8,"hazard":"flood","note":"water on road"},
  {"type":"shelter_capacity","lat":42.265,"lon":23.118,"value":900,"source":"PBZN"}]'
# remove one
curl -X DELETE "$B/api/ground?id=NIMH:Iskar-1:river_level"
```

| Type | Unit | Index 0 → 1 | Effect |
|---|---|---|---|
| `pm25` / `pm10` | µg/m³ | 25→150 / 50→300 | air hazard within 15 km |
| `radiation` | µSv/h | 0.3→5 | technological hazard within 30 km |
| `river_level` | % of flood stage | 70→130 | flood within 20 km |
| `rain_1h` | mm/h | 15→60 | flood within 15 km |
| `wind_gust` | km/h | 60→130 | wind within 30 km |
| `air_temp` | °C | >35 or <−15 | temperature within 30 km |
| `ground_motion` | mm/day | 2→50 | landslide within 3 km |
| `structural` | 0–1 | 0.3→1 | technological within 1 km |
| `fire_detect` / `flood_detect` | 0/1 | – | fire / flood within 5 km |
| `citizen_report` | 0–1 severity | – | chosen hazard within 5 km, half weight |
| `road_closed` | 0/1 | – | blocks evacuation routes passing within 3 km |
| `shelter_capacity` | places | – | replaces assumed capacity of the nearest town |
| `power_outage` | customers | – | shown only |

A reading affects only the "now" hazard, never the forecast. It expires on its own (2 h to 30 days by type). A reading posted with the same source, station and type replaces the previous one.

## 9. Casualty estimates

Shown automatically on every crisis card (Overview) and in the situation report:

| Row | Meaning |
|---|---|
| **No action** | Nobody warned, nobody evacuated |
| **Current state** | Real warning time, minus people already evacuated; drops as the evacuation progresses |
| **Plan completed** | Everyone with an assigned shelter is out |

Fatalities are shown as expected (low–high). "Lives saved if plan completes" is the difference between the first and third rows. The tag says whether the method is a published model or an assumption.

What-if at any site, without declaring anything: open the site → Simulation → pick hazard → pick stage (Forecast = 72 h warning, Imminent = 24 h, Occurring = none) → **Estimate Casualties**.

```bash
curl -s -X POST $B/api/casualty/whatif -H 'Content-Type: application/json' \
  -d '{"site_id":"s003","hazard":"flood","intensity":0.95,"lead_h":24}'
```

For nuclear sites the table shows people still in the zone, not deaths. For earthquakes the three rows are equal: evacuation does not change the main shock. Wind, snow, temperature and air have no casualty model.

## 10. Exercises

**Exercise** has six ready scenarios: Iskar Dam flood, Sofia earthquake, Maritsa Iztok wildfire, Kozloduy radiological, Neftohim Burgas industrial, Varna storm.

Each has three stages. Run them in order to see the whole chain:

1. **forecast** – red flag for 72 h ahead, no crisis.
2. **imminent** – flag moves to 24 h.
3. **occurring** – crisis proposed → declare → approve → watch it run.

Custom scenario: open any site → Simulation → choose hazard and stage → **Start Exercise Here** (12 km radius).

Everything created during a scenario carries an **EX** tag and the top bar shows EXERCISE. **Remove All Scenarios** ends it; flags drop on the next recompute.

A scenario overlays live data, so you can run exercises in live mode too.

## 11. Asking the agents

**Ask**: free-text question to the coordinator, answered from the current picture only. Examples:

- "Кои обекти са застрашени в следващите 24 часа?"
- "What should I decide in the next 6 hours?"
- "Which sectors depend on the Kozloduy sites?"

Language follows the BG/EN switch.

## 12. Configuration (`config.toml`)

| Key | Default | Meaning |
|---|---|---|
| `general.mode` | `live` | `live` or `sim` |
| `general.cycle_minutes` | `30` | Monitoring interval |
| `general.auto_declare` | `false` | `true` declares a crisis without you |
| `general.exercise_speed` | `5` | Simulated minutes per real second in exercises |
| `ollama.model` | `llama3.1:8b` | Any model you have pulled |
| `thresholds.*` | 25 / 50 / 75 | Yellow / orange / red |
| `cdse.client_id` / `client_secret` | empty | Turns on Sentinel-1, Sentinel-2 and Sentinel-5P products |
| `cdse.sweep_per_cycle` / `sweep_sectors` | 2 / dams, hydro, nuclear, gas/oil, thermal | Routine satellite coverage per cycle (uses your CDSE quota) |
| `cdse.wms_instance` / `wms_layers` | empty | Your Sentinel Hub imagery layers on the map |
| `imagery.max_cloud` / `prefetch` | `40` / `true` | Cloud limit for Sentinel-2 images; fetch images in advance for orange/red sites |
| `cdse.monthly_requests` / `monthly_pu` / `budget_stop` | 30 000 / 30 000 / 0.8 | Your monthly Copernicus quota and where routine work pauses |
| `tracking.token` / `stale_min` / `simulate` / `osmand_speed_unit` | empty / 10 / true / knots | Vehicle tracking |
| `firms.map_key` / `source` | empty / `VIIRS_SNPP_NRT` | Active-fire hotspots |
| `traffic.tomtom_key` | empty | Road incidents, route speeds, traffic map layer |
| `traffic.sweep_minutes` / `route_minutes` / `flow_points` | 180 / 15 / 12 | Country sweep, route refresh for real plans, flow requests per refresh |
| `traffic.daily_limit` / `tile_daily_limit` / `budget_stop` | 2 500 / 50 000 / 0.9 | TomTom free tier and where routine work pauses |
| `traffic.event_weight` | `0.4` | Weight of a flooded/iced/windy road as hazard evidence |
| `nap.url` / `key` / `key_header` / `key_param` | empty | Bulgarian NAP DATEX II feed |
| `ground.sensor_community` / `ground.metar` | `true` | Live in-situ feeds on/off |
| `ground.metar_ids` | 5 Bulgarian airports | ICAO codes to read |
| `population.elderly_share` | `0.24` | Placeholder 65+ share; per-town `"elderly"` in `data/settlements.json` overrides it |

Environment overrides: `KRIZA_MODE`, `KRIZA_DB`, `OLLAMA_URL`, `OLLAMA_MODEL`, `CDSE_CLIENT_ID`, `CDSE_CLIENT_SECRET`, `FIRMS_MAP_KEY`, `TOMTOM_API_KEY`, `NAP_API_KEY`.

Restart after changes.

Data you can edit:

- `data/sites.json` – sites, sector, coordinates. Fix the ones with `"geo": "unverified"`.
- `data/settlements.json` – towns and population used for evacuation.
- `app/model.py` – vulnerability matrix, criticality, sector dependencies, hazard formulas.
- `app/ground.py` – ground reading types and thresholds.
- `app/casualty.py` – fatality rates and model parameters.
- `tools/import_power_plants.py` – re-import plant coordinates, capacity and reservoir volumes (see README).

## 13. API

```bash
B=http://127.0.0.1:8080
curl -s $B/api/state | jq '.sitrep.en, .alerts[0]'
curl -s $B/api/site/s036 | jq .risk
curl -s -X POST $B/api/cycle
curl -s -X POST $B/api/scenario -H 'Content-Type: application/json' \
     -d '{"key":"flood_iskar","stage":"forecast"}'
curl -s -X DELETE $B/api/scenario
curl -s -X POST $B/api/crisis/C0001/declare          # or dismiss, close
curl -s -X POST $B/api/evac/P0001/approve            # pause resume complete cancel return close
curl -s -X POST $B/api/evac/P0001/expand -H 'Content-Type: application/json' -d '{"radius_km":45}'
curl -s -X POST $B/api/evac/P0001/progress -H 'Content-Type: application/json' \
     -d '{"town_id":"t037","evacuated":5000}'
curl -s -X POST $B/api/site/s003/satellite            # fresh Sentinel products for one site
curl -s "$B/api/site/s003/imagery?product=s1_vv" | jq .after   # radar image of Iskar Dam
curl -s "$B/api/tracking/osmand?id=BUS-12&lat=43.77&lon=23.73&speed=20"   # a vehicle position
curl -s $B/api/state | jq '.satellite.detections[0]'
curl -s $B/api/state | jq '.traffic.summary'            # road incidents and evacuation-route states
curl -s -X POST $B/api/traffic/refresh                    # fetch traffic now
curl -s -X POST $B/api/ask -H 'Content-Type: application/json' -d '{"q":"status?","lang":"en"}'
```

Interactive docs: `http://127.0.0.1:8080/docs`.

## 14. Troubleshooting

| Symptom | Fix |
|---|---|
| Feed marked "!", "ConnectError / ProxyError" | No internet or proxy blocks the host. Needed: `api.open-meteo.com`, `flood-api.open-meteo.com`, `air-quality-api.open-meteo.com`, `www.seismicportal.eu`, `catalogue.dataspace.copernicus.eu`, `data.sensor.community`, `aviationweather.gov`, `identity.dataspace.copernicus.eu`, `sh.dataspace.copernicus.eu`, `firms.modaps.eosdis.nasa.gov`, `tiles.maps.eox.at`, `maps.effis.emergency.copernicus.eu`, `api.tomtom.com` |
| Feed marked "!", HTTP 429 | Open-Meteo rate limit. Raise `cycle_minutes` or `cell_deg` |
| Top bar shows "LLM –" | Hover it for the reason: `ollama serve` not running, wrong `ollama.url`, or model not pulled (`ollama pull <model>`) |
| AI answers slow | Use a smaller model, e.g. `llama3.2:3b` |
| Map has no background | No internet for OpenStreetMap / EOX tiles; markers still work |
| A phone's vehicle never appears | The phone cannot reach the computer: start with `HOST=0.0.0.0`, check the IP and firewall, and that the URL ends with `/api/tracking/osmand/<token>` |
| Vehicle speeds or ETAs look wrong | Change `tracking.osmand_speed_unit` |
| Satellite product says "not set up" | Add the CDSE credentials or FIRMS key (section 3) and restart |
| Sentinel product says "failing" with HTTP 401/403 | Wrong CDSE client, or the account has no Sentinel Hub access; check on dataspace.copernicus.eu |
| Sentinel product says HTTP 429 | CDSE quota or rate limit; lower `cdse.sweep_per_cycle` |
| Satellite Images says no suitable acquisition | Sentinel-2 was too cloudy in the window; switch to radar, or raise `imagery.max_cloud` |
| Satellite image is black or empty | No data for that day over the site (edge of a satellite pass); press Refresh Images or choose another product |
| Old exercise crises/plans after restart | State persists in `data/kriza.db`. Stop the app, delete the file, start again |
| Traffic says "needs a TomTom key" | Add `traffic.tomtom_key` (section 7a) and restart |
| Traffic feed failing with HTTP 403 | Wrong key, or the key has no Traffic API enabled in the TomTom dashboard |
| Traffic says "paused: daily TomTom budget reached" | Free tier nearly used; it resets at 00:00 UTC. Raise `sweep_minutes` or lower `flow_points` |
| Agent shows a red "!" | Error text is under its name in Agents; details in the terminal log |

## 15. Tests

```bash
python tests/smoke.py          # full chain in sim mode
python tests/test_ground_casualty.py   # ground readings, re-planning, casualty model
python tests/test_satellite.py         # satellite parsers, flood/fire/SO2 detections, images
python tests/test_tracking.py          # GNSS vehicles, energy-site data, Copernicus quota
python tests/test_traffic.py           # traffic parsers, closures -> re-plan, route speeds
python tests/test_parsers.py   # feed parsers and hazard maths
```
