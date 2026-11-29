---
marp: true
paginate: true
title: КРИЗА – Система за прогнозиране и анализ на жизнената среда при кризи
description: Multi-agent crisis forecasting for Bulgarian critical infrastructure with Copernicus satellite data
style: |
  section { font-size: 22px; }
  section table { font-size: 18px; }
  section h2 { margin-bottom: 0.3em; }
  section p em { color: #636366; }
---

# КРИЗА

## Система за прогнозиране и анализ на жизнената среда при кризи от различен характер

**Crisis forecasting and living-environment analysis for Bulgarian critical infrastructure**

11 local AI agents · Copernicus satellite data (CASSINI) · ground sensors · road traffic · Galileo/GPS tracking

November 2026

<!--
Speaker notes: one sentence – KRIZA watches 151 critical sites, raises a flag before a hazard arrives, and when it does arrive, helps run and finish the evacuation.
-->

---

## The problem

- **151 critical sites** in 17 sectors: dams, nuclear, power plants, grid, gas and oil, hospitals, transport, telecom, government.
- Hazards **cascade**: a substation failure stops water pumping, a flood stops a power plant.
- The data exists but is **scattered**: weather forecasts, river forecasts, satellites, sensors, citizens' reports.
- Decisions need **lead time**, not only a report after the fact.
- During an evacuation, the operations room rarely knows **where people and vehicles actually are**.

---

## What KRIZA does

| Step | What happens |
|---|---|
| 1. Monitor | Every 30 minutes: weather, river flow, air quality, earthquakes, satellites, ground sensors |
| 2. Forecast and flag | Risk now, within 24 h and within 72 h for every site; flags **before** the hazard arrives |
| 3. Confirm | Satellites observe what is happening now: "confirmed by Sentinel-1" |
| 4. Decide | Proposes a crisis; **the operator declares it** |
| 5. Evacuate | Builds the plan, tracks vehicles by GNSS, counts people out, adapts the zone |
| 6. Keep services running | Backups, dependants and restoration priority per sector |

The human decides. Agents propose, explain and execute.

---

## Eleven local agents

| # | Agent | Job |
|---|---|---|
| 1 | Observer | Copernicus feeds, satellite sweep, fire hotspots |
| 2 | Hazard analyst | 9 hazards × 3 horizons per site, with the source of every value |
| 3 | Risk assessor | Hazard × vulnerability × criticality + cascading dependencies |
| 4 | Early warning | Flags, forecast flags, crisis proposals |
| 5 | Evacuation controller | Zone, settlements, shelters, waves, plume, re-planning |
| 6 | Service continuity | Sector status, backups, restoration order |
| 7 | Coordinator | Cycles, situation report, operator decisions, Q&A |
| 8 | Ground data | Sensors, institutions, citizens' reports |
| 9 | Casualty estimator | Possible casualties under three courses of action |
| 10 | Evacuation tracking | Live Galileo/GPS positions of buses, ambulances, teams |
| 11 | Road traffic | Incidents and closures, live speed on every evacuation route |

Each agent has its own role for a **local LLM (Ollama)**; scores and plans are deterministic and explainable.

---

## How the agents work together

```mermaid
flowchart LR
  C[Coordinator] -->|tick| G[Ground data]
  G --> O[Observer<br/>satellites]
  O --> H[Hazard analyst]
  H --> R[Risk assessor]
  R --> W[Early warning]
  R --> S[Service continuity]
  R -->|elevated sites| O
  W -->|crisis proposed| OP((Operator))
  OP -->|declare| E[Evacuation controller]
  E --> K[Casualty estimator]
  T[Tracking<br/>GNSS] --> E
  W & S & E & K --> C
```

All agents run in one local process and talk over a message bus. Every message is visible in the app.

<!--
If the slide tool does not render Mermaid: Observer → Hazard → Risk → Warning → Operator → Evacuation, with Tracking feeding Evacuation and the Coordinator summarising everything.
-->

---

## Satellite data: Copernicus (CASSINI)

| Product | What KRIZA measures | Hazard |
|---|---|---|
| **Sentinel-1** radar | Water extent around each site, latest pass vs. baseline; works through cloud and at night | Flood |
| **Sentinel-2** optical | Water (NDWI) and burn scars (NBR) | Flood, wildfire |
| **Sentinel-5P** TROPOMI | SO2 over refineries, power plants, nuclear and defence sites | Industrial accident, air |
| **VIIRS / MODIS** (NASA FIRMS) | Active-fire hotspots within 5 km | Wildfire |
| **GloFAS** (Copernicus EMS) | River discharge and 7-day forecast | Flood |
| **CAMS** (Copernicus Atmosphere) | Air quality and 72 h forecast | Air |
| **EFFIS** (Copernicus EMS) | Fire danger map layer | – |

Forecasts give the **lead time**. Satellites **confirm** that it started and **show where**.

---

## Real satellite images in the app

![h:420](img/live-sentinel1-iskar.png)

Iskar Dam. Left: Sentinel-2 mosaic as the map. Right: **real Sentinel-1C radar**, 10 Nov vs. 27 Nov 2026, with a slider to compare. Water is black.

<!--
Live data from the Copernicus Data Space Ecosystem, fetched by KRIZA with a free Copernicus account. Radar sees through November cloud, which optical satellites cannot.
-->

---

## Satellite evidence drives the flags

![h:420](img/flags-satellite-confirmed.png)

Purple always means "seen by a satellite". Every flag names its source; the site panel shows what was observed and the time series against the baseline. *(Exercise data.)*

---

## Three products, three ways of seeing

![h:420](img/imagery-swir-fire.png)

True colour (what the eye sees), **SWIR** (sees through smoke: burn scars dark red, fire front orange), **radar** (through cloud). The panel opens on the product that fits the hazard. *(Simulated images in exercise mode, stamped as such.)*

---

## Ground data

| From the field | In KRIZA |
|---|---|
| Citizen air sensors (sensor.community), airport weather | Live feeds |
| River levels, radiation, rain, slope movement | Pushed by institutions and gateways |
| IoT detectors (fire, flood), structural monitoring | Pushed by sensor networks |
| Citizens' reports | Count half until a sensor confirms |
| Road closures | Evacuation routes through them are flagged and re-planned |
| Shelter capacity | Replaces the planning assumption |

One API for any sensor: `POST /api/ground`.

---

## Risk: now, 24 h, 72 h

- **Hazard** (0–1): flood, wildfire, heat/cold, storm, snow, air, earthquake, technological accident, landslide.
- **× vulnerability** of the sector to that hazard, **× criticality** of the sector.
- **+ cascade**: a site inherits part of the risk of what it depends on (power, water, telecom) within 60 km.
- Levels: yellow ≥ 25, orange ≥ 50, red ≥ 75.

The signature of the interface: **12 · 40 · 80** – low now, red in 72 h means *you still have time*.

---

## Early warning in practice (exercise)

1. **Forecast (72 h):** "Kozloduy NPP: red risk – forecast ≤ 72 h". No crisis yet. Time to prepare.
2. **Imminent (24 h):** the flag moves closer; continuity actions appear.
3. **Occurring:** risk red *now* → crisis **proposed** → operator **declares** → evacuation plan drafted.

Nothing moves without the operator. Every exercise item carries an **EX** tag.

---

## Evacuation control

![h:420](img/evacuation-gnss.png)

Zone by hazard (30 km nuclear; dam-break zone by reservoir volume), settlements in waves, nearest shelters with capacity, **never downwind of a release**, travel times, shortfall warnings. Pause, resume, expand the zone, re-plan around closed roads, authorise return.

---

## Live vehicle tracking: Galileo / GPS

- Buses, ambulances and teams report positions from a phone (**Traccar Client**, OsmAnd) or any tracker.
- States: loading at a settlement · en route with ETA · at shelter · no signal · **stopped in the danger zone** (alert).
- A real vehicle that delivers people to a shelter **adds them to the evacuated count**.
- Galileo-capable receivers use Galileo automatically alongside GPS.

The operations room sees where the evacuation *is*, not only where it was planned.

---

## Road traffic on the evacuation routes

- **TomTom Traffic** (free tier) across Bulgaria: accidents, jams, roadworks, closures, flooded and iced roads.
- A **closed road** becomes a ground reading: the evacuation controller sees the blocked routes and **re-plans** around them.
- Every route of a running plan: **free · slow · jam · closed**, with the ETA under current traffic.
- A flooded road is weak extra evidence for the flood hazard nearby.
- Optional: Bulgarian **National Access Point** (DATEX II) after registration.

---

## Possible casualties: three courses of action

| Hazard | Method |
|---|---|
| Earthquake | USGS PAGER empirical model (Jaiswal & Wald 2009) |
| Dam break | Graham 1999 (USBR DSO-99-06): flood severity × warning time |
| Other floods | Jonkman et al. 2008 |
| Radiological | People still in the zone (no fatality model) |
| Fire, industrial, landslide | Placeholder rates, labelled "assumption" |

Shown as **no action · current state · plan completed**. Exercise example, Iskar dam break: ~2,000 with no warning vs. ~400 with 24 h warning. *Planning figures, not forecasts.*

---

## Real data, checked sources

![h:420](img/kozloduy-verified-quota.png)

- 13 energy sites corrected from the **JRC hydro power plant database** and the **WRI Global Power Plant Database**: capacity, reservoir volume.
- Copernicus quota shown in the app (30,000 requests and processing units per month); routine work pauses at 80%.

---

## Interface

- Designed with Apple's Human Interface Guidelines: levels carried by **shape**, not only colour; contrast measured; keyboard and screen-reader labels.
- Light and dark appearance follow the system; **Bulgarian / English**.
- Ask the coordinator in plain language: *"Which sites are at risk in the next 24 hours?"*

![h:260](img/dark-mode.png)

---

## Demo script (10 minutes)

1. **Overview:** sites by level, Satellite Picture, situation report.
2. **Satellite:** products working, open Iskar Dam → radar before/after, *Show on Map*.
3. **Exercise → Kozloduy, Forecast:** forecast flag 72 h ahead, no crisis.
4. **Occurring:** crisis proposed → *Declare Crisis* → plan → *Approve and Start*.
5. **Evacuation:** buses moving, ETAs; send one real position from a phone (Traccar Client).
6. **Casualty estimate** on the crisis card; Iskar dam what-if: no warning vs. 24 h.
7. **Ask:** "What should I decide in the next 6 hours?"
8. **Remove All Scenarios:** everything stands down.

---

## Status: what is verified

| Verified | Not yet verified |
|---|---|
| All agents end to end, 7 automated test suites | Calibration of thresholds against real Bulgarian events |
| Live Sentinel-1/2/5P statistics and real images (Copernicus account) | VIIRS/MODIS hotspots (needs a FIRMS key) |
| Weather, river, air, earthquake feeds | Tracking with a real phone in the field; live TomTom and NAP traffic feeds |
| 13 energy sites with checked coordinates | 32 sites with unverified locations (offices, headquarters) |

---

## Limitations

- Risk weights and satellite thresholds are **screening heuristics**; they need calibration with past events.
- Evacuation zones are **circles**, routes are straight lines × 1.3 (traffic speed is read on the nearest major road), shelter capacity is an assumption (8% of a town) unless reported.
- Casualty figures are **order-of-magnitude** planning numbers; no flood depth maps, building stock or time of day.
- No open feed for radiation monitors or river gauges yet: they arrive by push.
- Decision support only: **the operator declares crises and approves evacuations**.

---

## Next steps

- Connect institutional feeds: NIMH river gauges, the radiation monitoring network, fire service resources.
- Flood-wave direction and inundation maps instead of circles; road routing with live traffic (TomTom Routing API) instead of straight-line routes.
- Population and vulnerability data from NSI per settlement.
- Galileo OSNMA-authenticated positions for evacuation vehicles.
- Calibrate against past events (e.g. the 2014 floods and the 2024 wildfires).

---

## Technology

- Python, FastAPI, 11 asyncio agents on one message bus, SQLite.
- Local LLM via **Ollama** (llama3.1:8b); works without it on rule-based text.
- Leaflet map, single-page dashboard, no external front-end dependencies.
- Runs on a laptop: `./run.sh` · exercise mode: `KRIZA_MODE=sim ./run.sh`.
- Data stays local; only open data services and your Copernicus and TomTom accounts are contacted.

---

## Data sources and credits

- Contains modified **Copernicus Sentinel** data 2026, processed in the Copernicus Data Space Ecosystem.
- Copernicus Emergency Management Service (GloFAS, EFFIS) and Atmosphere Monitoring Service (CAMS), via Open-Meteo.
- Sentinel-2 cloudless – https://s2maps.eu by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2024).
- NASA FIRMS (VIIRS/MODIS), EMSC (earthquakes), sensor.community, NOAA aviation weather.
- Traffic data © TomTom; Bulgarian National Access Point for road data (sipbg.gov.bg).
- JRC hydro power plant database; WRI Global Power Plant Database.
- Casualty models: USGS PAGER (Jaiswal & Wald 2009), USBR DSO-99-06 (Graham 1999), Jonkman et al. 2008.
- Map data © OpenStreetMap contributors.

---

# Благодаря · Thank you

**КРИЗА** – from data to decision, before the crisis.
