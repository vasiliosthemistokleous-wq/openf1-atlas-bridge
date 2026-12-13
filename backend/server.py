"""Web UI for the OpenF1 -> ATLAS bridge.

    python server.py              then open http://localhost:8888
    python server.py --port 9000

Pick year -> Grand Prix -> session -> drivers -> laps -> speed and press Start. Each selected
driver is streamed into ATLAS as its own session via the Stream API (see replay.py).
"""
import argparse
import logging
import os
import threading
import time
from collections import deque

import pandas as pd
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

import replay
from bridge.openf1_source import OpenF1Session, get

FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend", "index.html")
app = FastAPI(title="OpenF1 ATLAS Bridge")
LOG = deque(maxlen=300)
STATE = {"status": "idle", "progress": 0.0, "utc": None, "title": "", "error": None}
_stop = threading.Event()
_worker: threading.Thread | None = None
RECORDER_COOLDOWN_S = 15         # gap between one replay ending and the next one opening sessions
_last_end = [-1e9]               # monotonic time the last replay finished/stopped


class _UiLog(logging.Handler):
    def emit(self, record):
        LOG.append(f"{time.strftime('%H:%M:%S')} {record.levelname[0]} {record.getMessage()}")


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger().addHandler(_UiLog())


def _records(df, cols):
    if df.empty:
        return []
    df = df[[c for c in cols if c in df.columns]]
    return df.astype(object).where(pd.notna(df), None).to_dict("records")


@app.get("/")
def index():
    return FileResponse(FRONTEND)


@app.get("/api/meetings")
def meetings(year: int):
    m = get("meetings", cache=False, year=year)
    if not m.empty:
        m = m[pd.to_datetime(m.date_start, format="ISO8601", utc=True) < pd.Timestamp.now(tz="UTC")]
        m = m.sort_values("date_start")
    return _records(m, ["meeting_key", "meeting_name", "country_name", "circuit_short_name", "date_start"])


@app.get("/api/sessions")
def sessions(meeting_key: int):
    s = get("sessions", cache=False, meeting_key=meeting_key)
    if not s.empty:
        # Only finished sessions: OpenF1 live data needs a paid account
        s = s[pd.to_datetime(s.date_end, format="ISO8601", utc=True) < pd.Timestamp.now(tz="UTC")]
        s = s.sort_values("date_start")
    return _records(s, ["session_key", "session_name", "session_type", "date_start", "date_end"])


@app.get("/api/drivers")
def drivers(session_key: int):
    d = get("drivers", session_key=session_key).drop_duplicates("driver_number")
    laps = get("laps", session_key=session_key)
    n = laps.groupby("driver_number").lap_number.max() if not laps.empty else pd.Series(dtype=int)
    d = d.assign(laps=d.driver_number.map(n).fillna(0).astype(int)).sort_values("driver_number")
    return _records(d, ["driver_number", "name_acronym", "full_name", "team_name", "team_colour", "laps"])


class StartRequest(BaseModel):
    model_config = {"extra": "forbid"}  # unknown options = error, never silently ignored
    session_key: int
    drivers: list[str]
    laps: str | None = None
    speed: float = 1.0
    hz: float = 10.0
    source_per_driver: bool = False


def _run(req: StartRequest):
    try:
        STATE.update(status="preparing", progress=0.0, error=None, utc=None)
        src = OpenF1Session(drivers=",".join(req.drivers), laps=req.laps or None, hz=req.hz,
                            session_key=req.session_key)
        STATE["title"] = f"{src.info.year} {src.gp} {src.session_code} ({src.circuit})"
        cars = replay.prepare(src)
        # ATLAS stream recorders crash ("can not stop service without starting it") and stay stopped
        # if new sessions arrive while they are still closing the previous replay's sessions.
        # So keep a gap after the last replay ended before opening new sessions.
        wait = RECORDER_COOLDOWN_S - (time.monotonic() - _last_end[0])
        if wait > 0:
            STATE["status"] = "preparing"
            logging.info("Waiting %.0f s for ATLAS recorders to close the previous sessions...", wait)
            _stop.wait(wait)
        if _stop.is_set():
            STATE["status"] = "stopped"
            return
        STATE["status"] = "streaming"

        def progress(frac, utc_ns):
            STATE.update(progress=frac, utc=time.strftime("%H:%M:%S", time.gmtime(utc_ns / 1e9)))

        replay.stream(src, cars, speed=req.speed, stop=_stop, progress=progress,
                      source_per_driver=req.source_per_driver)
        STATE["status"] = "stopped" if _stop.is_set() else "done"
    except Exception as e:
        logging.exception("Replay failed")
        STATE.update(status="error", error=str(e))
    finally:
        _last_end[0] = time.monotonic()


@app.post("/api/start")
def start(req: StartRequest):
    global _worker
    if _worker and _worker.is_alive():
        raise HTTPException(409, "A replay is already running - stop it first")
    if not req.drivers:
        raise HTTPException(400, "Pick at least one driver")
    _stop.clear()
    LOG.clear()
    _worker = threading.Thread(target=_run, args=(req,), daemon=True)
    _worker.start()
    return {"ok": True}


@app.post("/api/stop")
def stop():
    _stop.set()
    return {"ok": True}


@app.get("/api/status")
def status():
    return {**STATE, "running": bool(_worker and _worker.is_alive()), "log": list(LOG)[-60:]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="OpenF1 -> ATLAS bridge web UI")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8888)
    args = ap.parse_args()
    logging.info("Bridge UI on http://%s:%d", "localhost" if args.host == "127.0.0.1" else args.host, args.port)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
