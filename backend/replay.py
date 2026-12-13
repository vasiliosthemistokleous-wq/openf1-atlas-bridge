"""Replay an OpenF1 session into ATLAS via the Stream API - one ATLAS session per driver.

Web UI (pick year / Grand Prix / session / drivers):  python server.py  -> http://localhost:8888

CLI examples:
  python replay.py --session-key 9574 --drivers VER,HAM --laps 1-5
  python replay.py --year 2024 --country Belgium --session Race --drivers VER --speed 10
  python replay.py ... --dry-run          # fetch + resample only, no Stream API needed

--speed 1 replays in real time (feels live in ATLAS), 4 = 4x faster, 0 = as fast as possible.
Timestamps are the real session times, so ATLAS shows the actual time of day of the session.
"""
import argparse
import logging
import threading
import time

import numpy as np

from bridge.openf1_source import SIGNALS, OpenF1Session

log = logging.getLogger("replay")


def prepare(src):
    """Fetch + resample every selected driver. Returns list of car dicts."""
    cars = []
    for _, d in src.drivers.iterrows():
        log.info("Preparing %s (%s) ...", d.name_acronym, d.team_name)
        cars.append({"driver": d, "data": src.driver_signals(d), "markers": src.driver_markers(d),
                     "details": src.session_details(d), "mi": 0, "lap_count": 0})
    return cars


def stream(src, cars, speed=1.0, batch_seconds=1.0, stream_api="localhost:13579",
           key_generator="localhost:15379", data_source="Default", stop: threading.Event | None = None,
           progress=None, source_per_driver=False):
    """Send all cars to the Stream API. progress(fraction, utc_ns) is called per batch.
    source_per_driver: each car on its own data source named after the driver (VER, NOR...),
    so ATLAS can run one Stream Recorder per car (Data Source = VER, ...)."""
    from concurrent.futures import ThreadPoolExecutor

    from bridge.atlas_writer import AtlasWriter
    stop = stop or threading.Event()
    params = src.parameters()
    started = []
    # One worker per car: sessions are created together and every batch goes out for all
    # cars at the same time (each car has its own writer / gRPC channel / packet counter).
    pool = ThreadPoolExecutor(max_workers=max(1, len(cars)), thread_name_prefix="car")

    def open_session(c):
        ds = str(c["driver"].name_acronym) if source_per_driver else data_source
        w = AtlasWriter(stream_api, key_generator, ds)
        try:
            w.check_connection()
        except Exception as e:
            raise ConnectionError(f"Cannot reach Stream API at {stream_api} - is Docker running "
                                  f"(docker compose up -d)? {e}") from e
        w.start_session(src.identifier(c["driver"]), params, c["details"])
        c["w"] = w
        log.info("%s ready -> data source '%s'", src.identifier(c["driver"]), ds)
        return c

    def send_batch(c, i, j, start_ns, end_ns):
        w, data, markers = c["w"], c["data"], c["markers"]
        for p in params:
            w.send_periodic(p.identifier, data[p.name][i:j], start_ns, src.interval_ns)
        # Markers only once the data covering their timestamp has been sent
        while c["mi"] < len(markers) and markers[c["mi"]][0] <= end_ns:
            ts, label, mtype, desc = markers[c["mi"]]
            value = 0
            if mtype == "Lap Trigger":
                c["lap_count"] += 1
                value = c["lap_count"]  # sequential lap index within the session
            w.send_marker(int(ts), label, mtype, desc, value=value)
            c["mi"] += 1

    try:
        futures = [pool.submit(open_session, c) for c in cars]
        errors = []
        for f in futures:
            try:
                started.append(f.result())
            except Exception as e:
                errors.append(e)
        if errors:
            raise errors[0]
        log.info("All %d sessions open - streaming in parallel", len(started))

        batch = max(1, int(round(batch_seconds * src.hz)))
        n = len(src.grid)
        wall0 = time.monotonic()
        for i in range(0, n, batch):
            if stop.is_set():
                log.info("Stopped by user")
                break
            j = min(i + batch, n)
            start_ns, end_ns = int(src.grid[i]), int(src.grid[j - 1])  # contiguous by construction
            for f in [pool.submit(send_batch, c, i, j, start_ns, end_ns) for c in cars]:
                f.result()  # wait for every car before the next batch (keeps cars in lock-step)
            if progress:
                progress(j / n, start_ns)
            if i // batch % 30 == 0:
                log.info("Sent %5.1f%% (%s UTC)", 100 * j / n, time.strftime("%H:%M:%S", time.gmtime(start_ns / 1e9)))
            if speed > 0:
                sleep = (j / src.hz) / speed - (time.monotonic() - wall0)
                if sleep > 0:
                    stop.wait(sleep)
        else:
            log.info("Replay complete")
    finally:
        def close(c):
            try:
                c["w"].end_session()
                c["w"].close()
            except Exception as e:
                log.warning("Error closing session: %s", e)
        # Close sessions together too (also any that opened before another car failed)
        opened = [c for c in cars if "w" in c]
        list(pool.map(close, opened))
        pool.shutdown(wait=True)


def dry_run(src, cars):
    for c in cars:
        log.info("== %s", src.identifier(c["driver"]))
        for k, v in c["details"].items():
            log.info("   %-20s %s", k, v)
        for k, v in c["data"].items():
            ok = ~np.isnan(v)
            log.info("   %-15s %-5s valid %5.1f%%  %11.5f .. %11.5f", k, SIGNALS[k][0], 100 * ok.mean(),
                     np.nanmin(v) if ok.any() else np.nan, np.nanmax(v) if ok.any() else np.nan)
        for ts, label, mtype, _ in c["markers"]:
            log.info("   marker %s  %-12s %s", time.strftime("%H:%M:%S", time.gmtime(ts / 1e9)), mtype, label)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session-key", type=int, help="OpenF1 session_key (overrides year/country/session)")
    ap.add_argument("--year", type=int, default=2024)
    ap.add_argument("--country", default="Belgium")
    ap.add_argument("--session", default="Race", help="Race, Qualifying, Sprint, Practice 1...")
    ap.add_argument("--drivers", default="VER", help="Comma list of numbers/acronyms, or 'all'")
    ap.add_argument("--laps", default=None, help="Lap range of the first driver, e.g. 1-5")
    ap.add_argument("--hz", type=float, default=10.0, help="Resample rate sent to ATLAS")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--batch-seconds", type=float, default=1.0)
    ap.add_argument("--stream-api", default="localhost:13579")
    ap.add_argument("--key-generator", default="localhost:15379")
    ap.add_argument("--data-source", default="Default")
    ap.add_argument("--source-per-driver", action="store_true",
                    help="Each driver on its own data source (VER, NOR...) - one ATLAS recorder per car")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        src = OpenF1Session(args.year, args.country, args.session, args.drivers, args.laps, args.hz,
                            session_key=args.session_key)
        log.info("OpenF1 %s | %s -> %s | %d samples/signal @ %g Hz",
                 src.session_key, src.t0, src.t1, len(src.grid), args.hz)
        cars = prepare(src)
        if args.dry_run:
            return dry_run(src, cars)
        stream(src, cars, args.speed, args.batch_seconds, args.stream_api, args.key_generator,
               args.data_source, source_per_driver=args.source_per_driver)
    except (ValueError, ConnectionError) as e:
        raise SystemExit(str(e))
    except KeyboardInterrupt:
        log.info("Interrupted")


if __name__ == "__main__":
    main()
