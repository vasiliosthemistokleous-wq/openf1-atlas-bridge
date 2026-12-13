# Setting up ATLAS for the OpenF1 bridge

Step-by-step configuration of ATLAS 10 to receive the bridge's sessions. You only do steps 1–3
once. Screenshot placeholders are marked *(screenshot: …)*.

- [1. Stream server connection](#1-stream-server-connection)
- [2. Stream Recorder(s)](#2-stream-recorders)
- [3. Choose a data source mode](#3-choose-a-data-source-mode)
- [4. Every replay](#4-every-replay)
- [5. Loading sessions and comparing drivers](#5-loading-sessions-and-comparing-drivers)
- [6. Displays](#6-displays)
- [Troubleshooting](#troubleshooting)

---

## 1. Stream server connection

*Tools > Options*, then the Stream Configuration (stream server) settings. Add a server or edit the existing one:

| Field | Value | Why |
|---|---|---|
| Friendly Name | `Stream Server` (any) | Label only |
| **Broker URL** | **`127.0.0.1:29092`** | Kafka's external port in `docker-compose.yml` |
| Domain Name | *(empty)* | `configs/AppConfig.json` uses `"Domain": ""`, so topics are `Data.<source>.Stream1` |
| Stream Creation Strategy | `TopicBased` | Matches `StreamCreationStrategy` in `AppConfig.json` |
| Enable Kafka Security | unticked | Local Kafka has no SASL/SSL |
| Kafka Tuning | defaults | |

*(screenshot: docs/images/atlas-stream-server.png)*

> **Why 29092 and not 9092?** On some PCs ATLAS's own background process `MAT.Atlas.WatchdogHost`
> listens on `127.0.0.1:9092`. With Kafka also on 9092, `localhost:9092` randomly reaches the
> watchdog instead of Kafka. ATLAS then logs thousands of
> `Invalid response size … (APIVERSION_QUERY)` / `brokers are down` errors and recorders connect
> unreliably. Moving Kafka to 29092 avoids it. Use `127.0.0.1` rather than `localhost` so Windows
> doesn't try IPv6 (`::1`) first.
>
> Check what owns a port in PowerShell:
> `Get-NetTCPConnection -LocalPort 9092 -State Listen | % { Get-Process -Id $_.OwningProcess }`

## 2. Stream Recorder(s)

*Session Browser > Recorders > **+** > Stream Recorder*, then fill in the Recorder Editor:

| Section | Field | Value |
|---|---|---|
| | Recorder Name | e.g. `Stream Recorder VER` |
| SQLRace database | Database engine | `SQLite` |
| | Database path | any `.ssndb` file. Use **…** to create or select one (an empty or invalid path makes the recorder fail with `connectionString` null) |
| Stream Recording | Stream Server | the server from step 1 |
| | **Stream Data Source** | `Default`, or the driver code: see step 3 |
| | Session Identifier Pattern | `*` |
| | Recording Mode | `Live with Catch Up` |
| | Group Id | *(empty)* |
| | Record VPS Sessions | unticked |
| Session Recording | **Session Identifier Source** | `Broker`: the session is named by the bridge (`190726_BEL_R1_VER`) |
| | **Session Details** | `Broker`: Driver, Car, Circuit, Weather… come from the bridge |
| | **Auto Record** | ☑ ticked |

Then press **Start** (▷). A running recorder shows ■.

*(screenshot: docs/images/atlas-recorder-editor.png)*

## 3. Choose a data source mode

The web UI's **ATLAS Data Source** option decides where each driver's session goes:

| Mode | Data source | Recorders needed |
|---|---|---|
| **Default** | every driver on `Default` | one recorder with *Stream Data Source* = `Default` |
| **One per driver** (recommended for 2+ drivers) | each driver on their 3-letter code | one recorder **per driver**, *Stream Data Source* = `VER`, `NOR`, `LEC`… |

With *One per driver*, each car is its own data source, the same way ATLAS treats real cars, and
session details never get mixed between drivers. Recorders are reusable: a `VER` recorder records
every future VER replay. The web UI lists the codes you need for the drivers you ticked.

## 4. Every replay

1. Make sure the recorders you need show **■ running**. After a Kafka or Docker restart, stop and start them.
2. In the web UI, pick session, drivers, laps and speed, then **Start streaming**.
3. The session appears in the Session Browser as **Live** and fills as data arrives.
4. **Stop** in the web UI (or the replay finishing) ends the sessions cleanly; they become **Historical**.

Notes:

- **Leave ~15 s between replays.** If new sessions arrive while recorders are still closing the
  previous ones, ATLAS recorders can fail with `can not stop service without starting it` and stay
  stopped. The bridge enforces this gap automatically.
- **A recorder that stopped** (▷) won't record until you start it again; Auto Record doesn't
  restart a stopped recorder. In testing, a recorder started manually with ▷ after such an error
  recorded one session and then stopped itself. If that keeps happening, delete and recreate the
  recorder with the settings above.
- **Same name twice:** replaying the same session and driver again gives the same identifier. In a
  session set, make sure you load the **Live** one, not an older Historical duplicate.

## 5. Loading sessions and comparing drivers

- Load a session from the Session Browser into a workbook (double-click or drag into a session set).
- **Compare drivers:** load several drivers' sessions into the same set. All drivers share one
  race clock and the same signal names, so `vCar:OpenF1` of VER and NOR overlay directly, and
  `sLap` lines laps up by distance.
- Laps are listed as `Out Lap`, `Lap N`, `In Lap`, `Pit Lane`, so you can select a single lap or *Fastest Lap*.

*(screenshot: docs/images/atlas-session-set.png)*

## 6. Displays

### Waveform / numeric

Add any `…:OpenF1` signal. Useful starting set: `vCar`, `nEngine`, `rThrottle`, `NBrake`, `NGear`,
`gLat`, `gLong`, `NTrackStatus`, `NFlagSC`, `NCarStatus`.

- `gLat` / `gLong` are in **g** (about ±4–5 g). `gLat` is **positive in right-hand corners**.
- For a coloured flag strip, add the 0/1 signals (`NFlagYellow`, `NFlagSC`, `NFlagRed`…) and give
  each its own colour.

*(screenshot: docs/images/atlas-waveform.png)*

### Circuit display

Generate the circuit with ATLAS's generator (circuit settings: *Circuit Generator Settings*):

| Setting | Value |
|---|---|
| X-Axis Mapping | `DistanceModeMapping (sLap)`, parameter `sLap:OpenF1` |
| Circuit Location Parameter Name | leave as is (`NEventLocation` is an ECU channel, not used) |
| End of straight parameter | `vCar:OpenF1` |
| Car Speed Parameter Identifier | `vCar:OpenF1` |
| Lateral G Parameter Identifier | `gLat:OpenF1` |
| Shape | `Circle` (closed circuit) |
| Gain | `1` |
| Invert Circuit When Generating | unticked |

Generate from a **clean lap**: a fast, green-flag lap with no pit stop or safety car, and not lap 1.
Then select the generated circuit under *Global Circuit Definition*. If the parameter fields still
show `…:Chassis`, ATLAS falls back to `…:OpenF1` with a `Resolve without AppName mapping` warning;
setting them explicitly removes the warning.

*(screenshot: docs/images/atlas-circuit.png)*

### Bing Map display

| Setting | Value |
|---|---|
| Parameters (press **P**) | `aLatitude:OpenF1` **first**, then `aLongitude:OpenF1` |
| GPS Data Format (press **D**) | Decimal Degrees |
| Lock Center to Data | on, to follow the car |
| Auto Refresh Rate (Hz) | 10 or more for smooth movement |

GPS comes from fitting OpenF1's X/Y onto OpenStreetMap (see the README). It's typically within
1–2 m of the centreline, so the car follows the racing line on the satellite image.

*(screenshot: docs/images/atlas-bing.png)*

### Events

The Event Display stays empty: race control is sent as **signals** (`NTrackStatus`, `NSectorFlag`,
`NDriverFlag`, `NFlag*`), not as ATLAS events. In testing, the Stream Recorder accepted event
definitions but stored no streamed events (`Processing Events for <session>, count = 0`).

---

## Troubleshooting

ATLAS log: `Documents\McLaren Applied Technologies\ATLAS 10\Logs\AtlasLog.txt` (or under `OneDrive\Documents`).

| Symptom | Look for in AtlasLog.txt | Fix |
|---|---|---|
| Sessions appear but contain no data | `Unable to handle packet ConfigurationData …` | A configuration was rejected. Report it with the log line; the bridge sends a single well-formed config. |
| Recorder doesn't react to a replay | No `SubscribeClient … <your session>` line | Recorder not running (▷) or wrong *Stream Data Source*. |
| Recorder fails to start | `Value cannot be null (Parameter 'connectionString')` | Set a valid SQLRace database path in the Recorder Editor. |
| Recorder stopped after a replay | `can not stop service without starting it`, then `Stopping SqlRaceRecorder` | Start it again; leave ~15 s between replays (the bridge enforces this). |
| Constant Kafka errors | `Invalid response size … APIVERSION_QUERY` | Broker URL must be `127.0.0.1:29092` (see step 1). |
| Circuit display warning | `Resolve without AppName mapping sLap:Chassis to sLap:OpenF1` | Harmless; set the circuit parameters to `…:OpenF1` to remove it. |
| `Collection was modified; enumeration operation may not execute` | appears when a catch-up reader hands over | Seen in normal operation; recording continues. |

Check what the bridge is sending: Kafka UI at http://localhost:8080 (topics `Data.<source>.Stream1`,
`System.SessionInfo`). Check the bridge itself: the log panel in the web UI, or the `start.bat` window.
