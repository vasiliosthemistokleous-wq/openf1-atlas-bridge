# Be the race engineer: real Formula 1 data, live in ATLAS

*Pick a Grand Prix, pick your drivers, press Start, and watch the race arrive in ATLAS the way
it does on the pit wall. Then pull it apart lap by lap, like an F1 engineer would.*

---

## The idea

ATLAS is the data analysis tool used across top-tier motorsport, including Formula 1 teams.
It's where engineers overlay laps, hunt for tenths in braking zones, check how tyres fade over a
stint, and see exactly where a car gains or loses time to its rival.

Most of us have never had a real F1 car's data to point it at. That's where
[OpenF1](https://openf1.org) comes in: a free, open-source API with real Formula 1 data from every
session since 2023, covering speed, RPM, throttle, brake, gear, track position, lap times, pit stops,
tyres, weather and every race control message.

**openf1-atlas-bridge** connects the two. It replays any F1 session into ATLAS through the Open
Streaming Architecture, so the data arrives exactly as it would from a car on track. One session per
driver, signals named the F1 way, laps and pit stops already split, flags and safety cars on the
timeline, and a satellite map that follows the car around the circuit.

Then it's your turn to analyse it like an F1 engineer:

- **Overlay Verstappen and Norris** on the same lap and see who brakes later into the Bus Stop.
- **Line up laps by distance** and spot where the time goes: corner entry, apex speed or traction.
- **Follow a stint**: lap times against tyre age and compound.
- **Replay the drama**: the safety car, the pit stops, the restart, all at their real race time.

## What you see in ATLAS

Press Start and, a few seconds later, each driver appears in the ATLAS Session Browser as a **live
session**, named like a real team run: `190726_BEL_R1_VER` (Belgian GP, Race, Verstappen). The session
details are filled in too: Driver `VER`, Car `RBR`, Circuit `Spa`, Weather `Dry`.

Inside, you get 48 signals:

| What | Signals |
|---|---|
| The car | speed `vCar`, engine `nEngine`, throttle `rThrottle`, brake `NBrake`, gear `NGear`, DRS |
| Where it is | GPS `aLatitude` / `aLongitude` for the Bing Map, lap distance `sLap` |
| How hard it's working | lateral and longitudinal g: `gLat`, `gLong` |
| The race | position, gap to the leader, gap to the car ahead, tyre compound and age |
| The weather | air and track temperature, pressure, humidity, wind, rain |
| Race control | track status (green / SC / VSC / red), yellow flags, blue flags, one signal per flag |
| The car's status | on track, in lap, pit lane, stopped in the box, out lap, number of stops |

Laps arrive as ATLAS lap triggers, so a pit stop reads just like it does in a real team's data:

```
Lap 9 → In Lap → Pit Lane → Out Lap → Lap 12
```

You can replay in **real time**, so it looks live, or at 2×, 5×, 10× or flat out.

## How it works, without too much jargon

**The plumbing.** The bridge uses the Open Streaming stack from the
[iRacing ATLAS bridge](https://github.com/atlas-dev-hub/example-bridge-service-iracing): Kafka, the
ATLAS Stream API and a Key Generator, all in Docker. A small Python program fetches the session from
OpenF1, prepares it and writes it to the Stream API. ATLAS's Stream Recorder picks it up from Kafka.

```
OpenF1 ──► bridge ──► Stream API ──► Kafka ──► ATLAS
```

**Making 4 Hz data look like a car.** OpenF1's telemetry comes in about four times a second, at
slightly irregular moments. ATLAS likes a steady, evenly spaced stream. So the bridge lays every
driver onto the same 10 Hz timeline: smooth signals like speed are interpolated, step signals like
gear hold their value, and genuine gaps stay gaps. Every timestamp is the real one from the race,
so the clock in ATLAS shows the actual time of day it happened.

**One car, one session.** Each driver streams to their own ATLAS data source named after them
(`VER`, `NOR`…). You decide which drivers to record by which Stream Recorders you run, just like
choosing which cars to log.

**A map without GPS.** The Bing Map display wants latitude and longitude, but OpenF1 only knows
where the car is on its own track grid. So the bridge looks up the real circuit layout on
OpenStreetMap and fits the car's path onto it, like laying tracing paper over a map until the lines
match. At Spa and Suzuka the fitted line sits about 1–2 m from the real track. It's done once per
circuit and remembered.

**A circuit map ATLAS can draw itself.** ATLAS builds its circuit display from speed and lateral g.
The bridge works out lateral g from how quickly the car's direction changes, and sends it the way
F1 data is expected: in **g**, and **positive in right-hand corners**. Feed ATLAS a clean lap and it
draws Spa correctly, matching the satellite map.

**Race control you can see at a glance.** Every flag and safety car message becomes a signal.
`NTrackStatus` steps through GREEN → SC → SC ENDING → GREEN, and each flag has its own on/off line
you can colour: yellow for yellows, orange for the safety car. In the 2026 Belgian GP, the safety car
line flips on at 13:05:25, the moment race control called it.

## A few tips from building it

- **ATLAS connects to Kafka on port 29092.** On some PCs ATLAS's own background process already
  uses 9092, so the bridge keeps clear of it.
- **Start your recorders before the replay** and give them a few seconds between runs. The bridge
  waits for you if you're quick.
- **2026 cars have no DRS.** The new rules replaced it with active aero, so DRS data appears for
  2023–2025 races only.
- **The first replay of a race downloads it; after that it's instant.** OpenF1's free tier is
  rate-limited, and the bridge keeps a local copy.

## Try it

You'll need Windows, Docker Desktop, Python 3.11+ and ATLAS 10 with the Stream Recorder.

```bat
git clone https://github.com/vasiliosthemistokleous-wq/openf1-atlas-bridge.git
cd openf1-atlas-bridge
scripts\start.bat
```

In ATLAS, point the stream server at `127.0.0.1:29092` and add a Stream Recorder with Data Source
`VER`. Open http://localhost:8888, pick a race with Verstappen, press Start, and grab a coffee. The
full step-by-step ATLAS setup is in [ATLAS_SETUP.md](ATLAS_SETUP.md), and the details are in the
[README](../README.md).

Lights out, and away we go.

*Data: OpenF1 and © OpenStreetMap contributors. Unofficial project, not associated with the
Formula 1 companies.*
