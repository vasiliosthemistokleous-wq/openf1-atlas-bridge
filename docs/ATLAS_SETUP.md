# Setting up ATLAS for the OpenF1 bridge

Step-by-step configuration of ATLAS 10 to receive the bridge's sessions. Steps 1–2 are done once
(plus one recorder per driver you want to record).

- [1. Stream server connection](#1-stream-server-connection)
- [2. One Stream Recorder per driver](#2-one-stream-recorder-per-driver)
- [3. Every replay](#3-every-replay)
- [4. Loading sessions and comparing drivers](#4-loading-sessions-and-comparing-drivers)
- [5. Displays](#5-displays)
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

> Enter the broker exactly as `127.0.0.1:29092`, the port the bridge's Kafka listens on.

## 2. One Stream Recorder per driver

Each driver is streamed to its **own data source named after the driver code** (`VER`, `NOR`,
`LEC`…), the same way ATLAS treats separate cars. Each recorder records one data source, so you
choose which drivers ATLAS records through the recorders you create and run.

*Session Browser > Recorders > **+** > Stream Recorder*, then fill in the Recorder Editor:

![Stream Recorder for VER](images/atlas-recorder-editor.png)

| Section | Field | Value |
|---|---|---|
| | Recorder Name | e.g. `Stream Recorder VER` |
| SQLRace database setting | Database engine | `SQLite` |
| | Database path | a `.ssndb` file. Use **…** to create or select one |
| | Delete on close / Auto Export SSN2 | `None` / unticked (optional) |
| Stream Recording Settings | Stream Server | the server from step 1 |
| | **Stream Data Source** | **the driver code**, e.g. `VER` |
| | Session Identifier Pattern | `*` |
| | Recording Mode | `Live with Catch Up` |
| | Group Id | *(empty)* |
| | Record VPS Sessions | unticked |
| Session Recording Settings | **Session Identifier Source** | `Broker`: the session is named by the bridge (`190726_BEL_R1_VER`) |
| | Session Identifier | leave the default (not used with Broker) |
| | **Session Details** | `Broker`: Driver, Car, Circuit, Weather… come from the bridge |
| | **Auto Record** | ☑ ticked |

Press **Start** (▷). A running recorder shows ■.

Repeat for every driver you want to record: `Stream Recorder NOR` with data source `NOR`, and so on.
Recorders are reusable, so a `VER` recorder records every future VER replay of any session. The web UI
shows which recorders the selected drivers need.

## 3. Every replay

1. Make sure the recorders you need show **■ running**. After a Docker or Kafka restart, stop and start them.
2. In the web UI, pick session, drivers, laps and speed, then **Start streaming**.
3. Each driver's session appears in the Session Browser as **Live** and fills as data arrives.
4. **Stop** in the web UI, or the replay finishing, ends the sessions cleanly; they become **Historical**.

Good practice:

- **Start the recorders before pressing Start** in the web UI.
- **A stopped recorder (▷)** doesn't record. Press ▷ to start it; with Auto Record ticked it then
  records every new session for its driver.

## 4. Loading sessions and comparing drivers

- Load a session from the Session Browser into a workbook (double-click or drag into a session set).
- **Compare drivers:** load several drivers' sessions into the same set. All drivers share one
  race clock and the same signal names, so `vCar:OpenF1` of VER and NOR overlay directly, and
  `sLap` lines laps up by distance.
- Laps are listed as `Out Lap`, `Lap N`, `In Lap`, `Pit Lane`, so you can select a single lap or *Fastest Lap*.

## 5. Displays

### Waveform / numeric

Add any `…:OpenF1` signal. A useful starting set: `vCar`, `nEngine`, `rThrottle`, `NBrake`, `NGear`,
`gLat`, `gLong`, `NTrackStatus`, `NFlagSC`, `NCarStatus`.

- `gLat` / `gLong` are in **g**. `gLat` is **positive in right-hand corners**, and `gLong` is positive when accelerating.
- For a coloured flag strip, add the 0/1 flag signals (`NFlagYellow`, `NFlagSC`, `NFlagRed`…) and give each its own colour.

### Circuit display

Generate the circuit with ATLAS's circuit generator (circuit settings, *Circuit Generator Settings*):

| Setting | Value |
|---|---|
| X-Axis Mapping | `DistanceModeMapping (sLap)`, parameter `sLap:OpenF1` |
| Circuit Location Parameter Name | leave the default |
| End of straight parameter | `vCar:OpenF1` |
| Car Speed Parameter Identifier | `vCar:OpenF1` |
| Lateral G Parameter Identifier | `gLat:OpenF1` |
| Shape | `Circle` |
| Gain | `1` |
| Invert Circuit When Generating | unticked |

Generate from a **clean lap**: a fast, green-flag lap with no pit stop or safety car, and not lap 1.
Then select the generated circuit under *Global Circuit Definition*.

### Bing Map display

| Setting | Value |
|---|---|
| Parameters (press **P**) | `aLatitude:OpenF1` **first**, then `aLongitude:OpenF1` |
| GPS Data Format (press **D**) | Decimal Degrees |
| Lock Center to Data | on, to follow the car |
| Auto Refresh Rate (Hz) | 10 or more for smooth movement |

GPS positions come from OpenF1's X/Y fitted onto the circuit's OpenStreetMap centreline (see the
README), typically within 1–2 m, so the car follows the racing line on the satellite image.

---

## Troubleshooting

| Problem | What to check |
|---|---|
| Nothing appears in ATLAS | Broker URL is `127.0.0.1:29092`; a recorder exists for the driver with *Stream Data Source* = the driver code; the recorder is started (■) before the replay. |
| Only some drivers appear | One recorder per driver: add recorders for the missing driver codes. |
| A session stays empty | Start the driver's recorder before pressing Start, then run the replay again. |
| The recorder won't start | Pick a database file with **…** next to *Database path* in the Recorder Editor. |
| Circuit parameters show `…:Chassis` | Set them to `vCar:OpenF1`, `gLat:OpenF1` and `sLap:OpenF1`. |

To see what the bridge sends, use the log panel in the web UI, or Kafka UI at http://localhost:8080.
