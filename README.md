# OpenF1 → ATLAS Bridge

Replay historical **Formula 1** sessions from the free [OpenF1 API](https://openf1.org) into **ATLAS**
through the Open Streaming Architecture (Stream API → Kafka → ATLAS Stream Recorder).

Pick a season, Grand Prix, session and drivers in a small web UI, press **Start**, and each driver
arrives in ATLAS as its own live session: speed, RPM, throttle, gear, GPS for the Bing Map,
lateral/longitudinal g, lap distance for the circuit display, flags, safety car, pit stops, tyres,
gaps and weather, with laps split into Out Lap / Lap N / In Lap / Pit Lane.

```
api.openf1.org ──► bridge (Python) ──► Stream API (gRPC :13579) ──► Kafka (:29092) ──► ATLAS Stream Recorder
                     fetch, cache,                 Docker                                  one session per driver
                     resample to 10 Hz,
                     derive gLat/sLap/GPS
```

> Built on the same Open Streaming stack as the
> [iRacing ATLAS bridge](https://github.com/atlas-dev-hub/example-bridge-service-iracing).
> The story behind it, and what was learned on the way, is in [docs/ARTICLE.md](docs/ARTICLE.md).

## Contents

- [Features](#features)
- [Prerequisites](#prerequisites)
- [Quick start](#quick-start)
- [Setting up ATLAS](#setting-up-atlas)
- [Using the web UI](#using-the-web-ui)
- [Command line](#command-line)
- [What you get in ATLAS](#what-you-get-in-atlas)
- [Troubleshooting](#troubleshooting)
- [Limitations](#limitations)
- [Project structure](#project-structure)
- [Credits and licence](#credits-and-licence)

## Features

- **Any finished session since 2023**: practice, qualifying, sprint and race, chosen from a web UI.
- **One ATLAS session per driver**, streamed in parallel, so every car uses the same F1-style signal names (`vCar`, `nEngine`, `gLat`…).
- **48 signals**, all on a 10 Hz grid: telemetry, GPS, g-forces, lap distance, timing, tyres, weather, flags and car status.
- **Laps and pit stops** as ATLAS lap triggers: `Out Lap`, `Lap N`, `In Lap`, `Pit Lane`.
- **GPS for the Bing Map display**: OpenF1 has no GPS, so the car's X/Y track position is fitted onto the real circuit from OpenStreetMap (typically 1–2 m median error).
- **Works with the ATLAS circuit generator**: `gLat` is in g with right-hand corners positive, and `sLap` follows the lap.
- **Race control as signals**: track status (SC / VSC / red), sector yellows, blue flags, plus one 0/1 signal per flag that you can colour in a display.
- **F1-style session naming and details**, e.g. `190726_BEL_R1_VER` with Driver `VER`, Car `RBR`, Circuit `Spa`.
- **Replay speed**: real time (it looks live in ATLAS), 2×, 5×, 10×, or as fast as possible.
- **Caching**: historical data is downloaded from OpenF1 once and replayed from disk afterwards.

## Prerequisites

| Requirement | Notes |
|---|---|
| **Windows 10/11** | ATLAS is Windows-only. The bridge itself is plain Python + Docker. |
| **[Docker Desktop](https://www.docker.com/products/docker-desktop/)** | Runs Kafka, the ATLAS Stream API, the Key Generator and Kafka UI. |
| **Python 3.11+** | [python.org](https://www.python.org/downloads/). Tested with 3.13. |
| **ATLAS 10** with the **Stream Recorder** | To receive and display the data. |
| **Internet access** | For OpenF1 and, once per circuit, OpenStreetMap (GPS fit). |

No OpenF1 account is needed for historical data.

## Quick start

1. **Get the code**

   ```bat
   git clone https://github.com/<your-account>/openf1-atlas-bridge.git
   cd openf1-atlas-bridge
   ```

2. **Run the start script**, by double-clicking `scripts\start.bat` or from a terminal:

   ```bat
   scripts\start.bat
   ```

   It starts Docker Desktop if needed, brings up the containers, creates `.venv` and installs
   dependencies (first run only), then starts the web UI and opens **http://localhost:8888**.
   Keep the window open while streaming. Use it again after every reboot.

3. **Set up ATLAS once**: see [Setting up ATLAS](#setting-up-atlas).

4. In the web UI pick a session and drivers, **start your ATLAS Stream Recorder(s)**, then press **Start streaming**.

<details>
<summary>Manual start (without the script)</summary>

```bat
docker compose up -d --wait
python -m venv .venv
.venv\Scripts\python -m pip install -r backend\requirements.txt
cd backend
..\.venv\Scripts\python server.py            :: http://localhost:8888
```

Stop with `Ctrl+C`; `docker compose down` stops the containers.
</details>

## Setting up ATLAS

Full step-by-step guide: **[docs/ATLAS_SETUP.md](docs/ATLAS_SETUP.md)**. The essentials:

**1. Stream server** (*Tools > Options*, Stream Configuration)

| Field | Value |
|---|---|
| Broker URL | **`127.0.0.1:29092`** |
| Domain Name | *(empty)* |
| Stream Creation Strategy | `TopicBased` |
| Enable Kafka Security | unticked |

> Kafka is on **29092**, not the usual 9092: on some PCs ATLAS's own `MAT.Atlas.WatchdogHost`
> listens on `127.0.0.1:9092`. Use `127.0.0.1` rather than `localhost`, so Windows doesn't try IPv6 first.

**2. Stream Recorder** (*Session Browser > Recorders > +*)

| Field | Value |
|---|---|
| Stream Server | the server above |
| Stream Data Source | `Default`, or a driver code (`VER`, `NOR`…) if you use *One per driver* |
| Session Identifier Pattern | `*` |
| Recording Mode | `Live with Catch Up` |
| Session Identifier Source / Session Details | `Broker` |
| Auto Record | ☑ ticked |

Press **Start** on the recorder **before** starting a replay.

**3. Which data source mode?**

- **Default**: every driver on data source `Default`, so one recorder covers them all.
- **One per driver** (recommended for several drivers): each driver gets its own data source (`VER`, `NOR`…). Create one recorder per driver with that code as its *Stream Data Source*. Session details stay with the right car.

## Using the web UI

<!-- Screenshot suggestion: docs/images/web-ui.png -->

| Control | What it does |
|---|---|
| **Year → Grand Prix → Session** | All finished sessions since 2023. Defaults to the Race. |
| **Drivers** | Tick one or more (cards in team colours with car number and laps). **All** / **None** buttons. |
| **ATLAS Data Source** | *Default* (one recorder) or *One per driver* (`VER`, `NOR`… one recorder each). The hint lists the codes to set up. |
| **From lap / To lap** | Laps **every selected driver completes**: `2`–`3` replays from the first car starting lap 2 until the last selected car finishes lap 3. Empty = whole session. One lap: same number in both. |
| **Speed** | `1×` real time (looks live), `2×`, `5×`, `10×`, or *Max* (no pacing). |
| **Rate** | Resample rate sent to ATLAS (10 Hz recommended; OpenF1 telemetry is ~4 Hz). |
| **Start / Stop** | Stop ends every ATLAS session cleanly. Progress, the race time being sent and a live log are shown underneath. |

The first replay of a session downloads it from OpenF1 (a whole race for several drivers takes a
minute or two; the free API is rate-limited). The first replay of a **circuit** also runs the GPS
fit (up to a minute). After that everything comes from `backend/cache/`.

If you start a replay within 15 s of the previous one ending, the bridge waits out the remainder
first, because ATLAS recorders can fail if new sessions arrive while they are still closing old ones.

## Command line

Everything in the UI is also available from `backend/replay.py`:

```bat
cd backend
:: 2024 Belgian GP race, VER + HAM, laps 1-5, real time
..\.venv\Scripts\python replay.py --session-key 9574 --drivers VER,HAM --laps 1-5

:: by year/country/session name (first match), 10x speed, one data source per driver
..\.venv\Scripts\python replay.py --year 2025 --country Japan --session Race --drivers LEC,NOR --speed 10 --source-per-driver

:: inspect what would be sent (details, every signal's range, lap markers) without Docker/ATLAS
..\.venv\Scripts\python replay.py --session-key 9574 --drivers VER --laps 8-13 --dry-run
```

| Option | Default | Meaning |
|---|---|---|
| `--session-key` | | OpenF1 `session_key` (unambiguous; shown in the UI log) |
| `--year --country --session` | 2024 Belgium Race | Alternative lookup (first match: the USA has three races) |
| `--drivers` | `VER` | Comma list of acronyms or car numbers, or `all` |
| `--laps` | whole session | e.g. `2-3`: laps every selected driver completes |
| `--speed` | `1` | 1 = real time, 0 = as fast as possible |
| `--hz` | `10` | Resample rate |
| `--source-per-driver` | off | Data source = driver code instead of `--data-source` |
| `--data-source` | `Default` | ATLAS data source |
| `--stream-api` / `--key-generator` | `localhost:13579` / `localhost:15379` | Stream API endpoints |
| `--dry-run` | | Fetch and process only, print a summary |

## What you get in ATLAS

### Sessions

One session per driver, named `ddmmyy_RACE_<RunType><RunNumber>_DRIVER`, using the session's local date:

| Example | Meaning |
|---|---|
| `190726_BEL_R1_VER` | 19 Jul 2026, Belgian GP, Race, Verstappen |
| `060425_JPN_FP2_LEC` | 6 Apr 2025, Japanese GP, Practice 2, Leclerc |

Race initials are the country code (`BEL`, `JPN`, `GBR`…). Countries with several races get their
own codes: `MIA`, `LVG` (Las Vegas), `USA` (Austin), `EMI` (Imola), `ITA` (Monza), `MAD` (Madrid), `ESP` (Barcelona).

**Session details** (set *Session Details = Broker* in the recorder):

| Field | Example |
|---|---|
| Driver | `VER` |
| Car | `RBR` (MCL, FER, MER, AMR, ALP, WIL, HAA, VRB, SAU, AUD, CAD) |
| Chassis Number | `1` (car number) |
| Circuit | `Spa` (F1 short names: Monaco, Barcelona, Yas Marina…) |
| Date of Recording | `19/07/2026` |
| Session Name / Session Number | run type / run number: `R` / `1`, `FP` / `2`, `Q` / `1`, `SQ`, `S`, `T` (testing) |
| Session Description | `Belgian GP` |
| Race/Test | `Race` (or `Test` for pre-season testing) |
| Weather | `Dry` / `Wet` (wet if any rain during the session) |
| Unit Data Source / Extra Notes | `OpenF1` / `OpenF1 session_key 11334` |

### Laps and pit stops

ATLAS lap triggers built from OpenF1 laps and pit stops:

```
Out Lap → Lap 1 → … → Lap 9 → In Lap → Pit Lane → Out Lap → Lap 12 → …
```

OpenF1's pit `date` is the pit **exit** (checked against the 80 km/h limiter), so entry is
`date − lane_duration`. The timing-line crossing that happens inside the pit lane is replaced by
`Pit Lane` (entry) and `Out Lap` (exit).

### Signals

All signals belong to application **`OpenF1`** (e.g. `vCar:OpenF1`) and are resampled to a fixed
10 Hz grid: continuous signals are interpolated, discrete ones hold their last value, and gaps over
the signal's limit are sent as *missing*. The first letter gives the quantity: t time, g acceleration,
T temperature, p pressure, v speed, s distance, a angle, n rotational speed, r ratio, N integer / enum.

| Group | Signals |
|---|---|
| **Car** (OpenF1 `car_data`, ~4 Hz) | `vCar` km/h, `nEngine` rpm, `rThrottle` %, `NBrake` 0/1, `NGear`, `NDRS` (raw code), `NDRSOpen` 0/1 |
| **Position** (`location`, ~4 Hz) | `sCarX`, `sCarY`, `sCarZ` m (OpenF1 track frame) |
| **GPS** | `aLatitude`, `aLongitude` deg (decimal degrees) |
| **Derived** | `gLat` g (**+ = right-hand corner**), `gLong` g, `sLap` m (distance since lap start), `tLapElapsed` s, `NLap` |
| **Timing** | `NRacePosition`, `tGapToLeader` s, `tInterval` s |
| **Tyres** | `NTyreCompound` (1 SOFT, 2 MEDIUM, 3 HARD, 4 INTERMEDIATE, 5 WET), `NTyreAge` laps |
| **Weather** (~1/min) | `TAir`, `TTrack` °C, `pAir` bar, `rHumidity` %, `vWind` m/s, `aWindDirection` deg, `NRainfall` 0/1 |
| **Race control** | `NTrackStatus` (1 GREEN, 2 VSC, 3 VSC ENDING, 4 SC, 5 SC ENDING, 6 RED, 7 CHEQUERED), `NSectorFlag` (0 CLEAR, 1 YELLOW, 2 DOUBLE YELLOW), `NYellowSectors`, `NDriverFlag` (0 NONE, 1 BLUE, 2 BLACK AND WHITE, 3 BLACK AND ORANGE, 4 BLACK) |
| **Flags, one 0/1 signal each** | `NFlagGreen`, `NFlagYellow`, `NFlagDoubleYellow`, `NFlagSC`, `NFlagVSC`, `NFlagRed`, `NFlagChequered`, `NFlagBlue` |
| **Car status** | `NCarStatus` (0 NO DATA, 1 ON TRACK, 2 OUT LAP, 3 IN LAP, 4 PIT LANE, 5 PIT STOP), `NOnTrack`, `NInPitLane`, `NPitStopped`, `NInLap`, `NOutLap` 0/1, `NPitStops` |

Enum signals are sent with an ATLAS text conversion (e.g. `4 → SC`), stored in the session's
configuration; if a display still shows the number, use the 0/1 `NFlag*` / `NOnTrack`… signals,
which need no labels. OpenF1 has no "safety car over" message, so `SC ENDING` turns `GREEN` at
the next lap start (the restart) and `VSC ENDING` after 15 s.

### GPS and the Bing Map

OpenF1 only provides X/Y in its own track frame. On the first replay of a circuit the bridge
geocodes it (Nominatim), downloads the raceway centreline from OpenStreetMap (Overpass, several
mirrors) and fits rotation and offset (scale held at ≈1) from the car's path onto it. The fit is
cached in `backend/cache/geo_<circuit_key>.json`; delete it to refit. Measured accuracy: Spa
median 2.1 m (p95 5.2 m), Suzuka 1.4 m (p95 3.7 m). Poor fits are rejected and GPS is sent as missing.

**Bing Map display:** add `aLatitude:OpenF1` **first**, then `aLongitude:OpenF1`; *GPS Data Format* = Decimal Degrees.

### Circuit display

Generate the circuit with ATLAS's own generator from a clean lap (a fast, green-flag lap, not lap 1):

| Setting | Value |
|---|---|
| X-Axis Mapping | DistanceModeMapping (sLap), parameter `sLap:OpenF1` |
| Car Speed Parameter Identifier | `vCar:OpenF1` |
| Lateral G Parameter Identifier | `gLat:OpenF1` |
| End of straight parameter | `vCar:OpenF1` |
| Gain | `1` |
| Invert Circuit When Generating | unticked |

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| **Start fails straight away** after a reboot | The web UI isn't running. Run `scripts\start.bat` again. |
| `Cannot reach Stream API at localhost:13579` | Docker isn't running: `docker compose up -d --wait` (or `start.bat`). |
| ATLAS log full of `Invalid response size … APIVERSION_QUERY` / brokers down | ATLAS is pointed at port **9092**. Use broker `127.0.0.1:29092`. |
| **Session appears but no data** | The recorder wasn't running when the replay started, or the data source doesn't match. Start the recorder first and check *Stream Data Source* (`Default` vs `VER`…). |
| Recorder shows ▷ (stopped) and doesn't pick up new replays | ATLAS recorders can stop after an internal error or after a single manually-started recording. Press ▷ again; check *Auto Record* is ticked; if it keeps stopping, recreate the recorder. |
| Recorder fails with `Value cannot be null (Parameter 'connectionString')` | Its SQLRace database setting is invalid. Choose or create a database file with **…** next to *Database path*. |
| `429 Too Many Requests` from OpenF1 | The free API is rate-limited. The bridge throttles and retries automatically; large first downloads just take longer. |
| No GPS (`aLatitude` missing) | OpenStreetMap/Overpass was unreachable (retried after 15 min), or the circuit isn't mapped as a raceway (street circuits). |
| Old sessions with the same name in a set | Identifiers repeat when you replay the same session and driver. Remove the finished duplicates from the set or session browser. |
| Watching what is sent | Kafka UI at [localhost:8080](http://localhost:8080) (topics `Data.<source>.Stream1`). |

More detail in [docs/ATLAS_SETUP.md](docs/ATLAS_SETUP.md#troubleshooting).

## Limitations

- **Historical sessions only.** OpenF1 live data needs a paid OpenF1 account (not supported here).
- **OpenF1 telemetry is ~4 Hz**, not team-grade data. Brake is on/off only; there are no tyre temperatures, steering or g sensors. `gLat`/`gLong` are derived from position and speed.
- **No DRS in 2026.** The 2026 rules replaced DRS with active aero and an overtake mode, which OpenF1 doesn't publish. `NDRS`/`NDRSOpen` are missing for 2026 and work for 2023–2025.
- **Street circuits** (Las Vegas, Monaco, Baku, Singapore…) may not be mapped as raceways in OpenStreetMap, so there may be no GPS. Everything else still works.
- **Race control is sent as signals, not ATLAS events.** The ATLAS Stream Recorder accepted event definitions but stored no streamed event data in testing, so events were removed.
- `gLat` can clip at pit entry, where OpenF1 position data jumps.

## Project structure

```
openf1-atlas-bridge/
├── backend/
│   ├── server.py              web UI + REST API (FastAPI, :8888)
│   ├── replay.py              replay engine + command line
│   ├── requirements.txt
│   ├── bridge/
│   │   ├── openf1_source.py   OpenF1 fetch/cache, resampling, derived signals, laps, flags, naming
│   │   ├── atlas_writer.py    ATLAS Stream API writer (session, config, data, markers)
│   │   └── geo.py             GPS georeferencing against OpenStreetMap
│   └── _generated/            Stream API gRPC/protobuf stubs
├── frontend/index.html        web UI (single file, no build step)
├── configs/AppConfig.json     Stream API configuration
├── docker-compose.yml         Kafka, Stream API, Key Generator, Kafka UI
├── scripts/start.bat          one-click start
├── tests/test_core.py         offline unit tests
└── docs/
    ├── ATLAS_SETUP.md         step-by-step ATLAS configuration
    └── ARTICLE.md             write-up: how it was built and what was learned
```

| Service | Port | |
|---|---|---|
| Kafka (external) | 29092 | ATLAS connects here |
| Stream API (gRPC) | 13579 | the bridge writes here |
| Key Generator | 15379 | unique config ids |
| Kafka UI | 8080 | [localhost:8080](http://localhost:8080) |
| Bridge web UI | 8888 | [localhost:8888](http://localhost:8888) |

**Tests:**

```bat
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest tests
```

## Credits and licence

- Data: [OpenF1](https://openf1.org) (free, open-source F1 API) and © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL), via Nominatim and Overpass.
- Open Streaming stack, Stream API stubs and Docker setup: [atlas-dev-hub/example-bridge-service-iracing](https://github.com/atlas-dev-hub/example-bridge-service-iracing) (MIT).
- ATLAS and the Open Streaming Architecture: [Motion Applied](https://atlas.motionapplied.com).

Released under the [MIT License](LICENSE).

*This project is unofficial and is not associated in any way with the Formula 1 companies. F1,
FORMULA ONE, FORMULA 1 and related marks are trademarks of Formula One Licensing B.V.*
