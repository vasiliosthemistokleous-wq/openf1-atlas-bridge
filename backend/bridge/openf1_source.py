"""Fetch an OpenF1 session and turn each driver into an ATLAS-ready car session.

One ATLAS session per driver, so signals use plain F1-style names (vCar, nEngine, NGear...).
OpenF1 data is irregular (~4 Hz telemetry, event-based timing/weather), so everything is put on
one fixed-rate grid: continuous signals are linearly interpolated, discrete/slow ones hold
their last value. Samples beyond a signal's max gap are sent as MISSING.

Naming convention (first letter = quantity):
  t time [s], g acceleration [g], T temperature [degC], p pressure [bar], v speed,
  s distance [m], a angle [deg], n angular velocity [rpm], r ratio [%], N unitless integer
"""
import hashlib
import logging
import os
import pickle
import time

import numpy as np
import pandas as pd
import requests

from .atlas_writer import Parameter
from .geo import georeference, to_latlon

log = logging.getLogger(__name__)
BASE = "https://api.openf1.org/v1"
CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cache")
CHUNK = pd.Timedelta(minutes=30)  # telemetry window per request (fewer requests = fewer 429s)
G = 9.81
MIN_REQUEST_INTERVAL = 0.6  # s between OpenF1 requests (free tier is rate limited)
_last_request = [0.0]


def _throttle():
    wait = _last_request[0] + MIN_REQUEST_INTERVAL - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last_request[0] = time.monotonic()

# name: (units, description, min, max, format). Descriptions are the ATLAS parameter descriptions.
SIGNALS = {
    # --- car_data (~4 Hz) ---
    "vCar":              ("km/h", "Vehicle speed",                    0, 380,     "%5.1f"),
    "nEngine":           ("rpm",  "Engine speed",                     0, 13000,   "%5.0f"),
    "rThrottle":         ("%",    "Throttle pedal position",          0, 100,     "%5.1f"),
    "NBrake":            ("",     "Brake switch",                     0, 1,       "%1.0f"),
    "NGear":             ("",     "Gear, 0 = neutral",                0, 8,       "%1.0f"),
    "NDRS":              ("",     "DRS state code",                   0, 14,      "%2.0f"),
    "NDRSOpen":          ("",     "DRS open",                         0, 1,       "%1.0f"),
    # --- location (~4 Hz) ---
    "sCarX":             ("m",    "Car position X, track frame",  -2000, 2000,    "%7.1f"),
    "sCarY":             ("m",    "Car position Y, track frame",  -2000, 2000,    "%7.1f"),
    "sCarZ":             ("m",    "Car position Z, track frame",  -2000, 2000,    "%7.1f"),
    "aLatitude":         ("deg",  "GPS latitude, derived",          -90, 90,      "%11.7f"),
    "aLongitude":        ("deg",  "GPS longitude, derived",        -180, 180,     "%11.7f"),
    # --- derived ---
    "gLat":              ("g",    "Lateral acceleration, + right",  -6.5, 6.5,    "%5.2f"),
    "gLong":             ("g",    "Longitudinal acceleration, + accel", -6.5, 6.5, "%5.2f"),
    "sLap":              ("m",    "Lap distance",                     0, 8000,    "%6.0f"),
    "tLapElapsed":       ("s",    "Lap elapsed time",                 0, 300,     "%6.2f"),
    "NLap":              ("",     "Lap number",                       0, 100,     "%3.0f"),
    # --- timing ---
    "NRacePosition":     ("",     "Race position",                    1, 22,      "%2.0f"),
    "tGapToLeader":      ("s",    "Gap to leader",                    0, 200,     "%6.3f"),
    "tInterval":         ("s",    "Gap to car ahead",                 0, 200,     "%6.3f"),
    # --- tyres (stints) ---
    "NTyreCompound":     ("",     "Tyre compound",                    0, 5,       "%1.0f"),
    "NTyreAge":          ("",     "Tyre age, laps",                   0, 80,      "%2.0f"),
    # --- weather (~1/min) ---
    "TAir":              ("degC", "Ambient air temperature",        -10, 60,      "%4.1f"),
    "TTrack":            ("degC", "Track surface temperature",      -10, 80,      "%4.1f"),
    "pAir":              ("bar",  "Ambient pressure",               0.8, 1.1,     "%6.4f"),
    "rHumidity":         ("%",    "Relative humidity",                0, 100,     "%4.1f"),
    "vWind":             ("m/s",  "Wind speed",                       0, 40,      "%4.1f"),
    "aWindDirection":    ("deg",  "Wind direction",                   0, 360,     "%3.0f"),
    "NRainfall":         ("",     "Rainfall",                         0, 1,       "%1.0f"),
    # --- race control (enums, see ENUM_LABELS) ---
    "NTrackStatus":      ("",     "Track status",                     0, 7,       "%1.0f"),
    "NSectorFlag":       ("",     "Sector flag, worst on track",      0, 2,       "%1.0f"),
    "NYellowSectors":    ("",     "Sectors under yellow",             0, 30,      "%2.0f"),
    "NDriverFlag":       ("",     "Driver flag",                      0, 4,       "%1.0f"),
    # --- one 0/1 signal per flag (colour each one in ATLAS) ---
    "NFlagGreen":        ("",     "Green flag, track clear",          0, 1,       "%1.0f"),
    "NFlagYellow":       ("",     "Yellow flag",                      0, 1,       "%1.0f"),
    "NFlagDoubleYellow": ("",     "Double yellow flag",               0, 1,       "%1.0f"),
    "NFlagSC":           ("",     "Safety car",                       0, 1,       "%1.0f"),
    "NFlagVSC":          ("",     "Virtual safety car",               0, 1,       "%1.0f"),
    "NFlagRed":          ("",     "Red flag",                         0, 1,       "%1.0f"),
    "NFlagChequered":    ("",     "Chequered flag",                   0, 1,       "%1.0f"),
    "NFlagBlue":         ("",     "Blue flag",                        0, 1,       "%1.0f"),
    # --- car status ---
    "NCarStatus":        ("",     "Car status",                       0, 5,       "%1.0f"),
    "NOnTrack":          ("",     "On track",                         0, 1,       "%1.0f"),
    "NInPitLane":        ("",     "In pit lane",                      0, 1,       "%1.0f"),
    "NPitStopped":       ("",     "Stationary in pit box",            0, 1,       "%1.0f"),
    "NInLap":            ("",     "In lap",                           0, 1,       "%1.0f"),
    "NOutLap":           ("",     "Out lap",                          0, 1,       "%1.0f"),
    "NPitStops":         ("",     "Pit stops completed",              0, 10,      "%2.0f"),
}
COMPOUNDS = {"SOFT": 1, "MEDIUM": 2, "HARD": 3, "INTERMEDIATE": 4, "WET": 5}
TRACK_STATUS = {1: "GREEN", 2: "VSC", 3: "VSC ENDING", 4: "SC", 5: "SC ENDING", 6: "RED", 7: "CHEQUERED"}
SECTOR_FLAG = {0: "CLEAR", 1: "YELLOW", 2: "DOUBLE YELLOW"}
DRIVER_FLAG = {0: "NONE", 1: "BLUE", 2: "BLACK AND WHITE", 3: "BLACK AND ORANGE", 4: "BLACK"}
# Enum signals: ATLAS shows the text via a TextConversion on the parameter
ENUM_LABELS = {
    "NTrackStatus": TRACK_STATUS,
    "NSectorFlag": SECTOR_FLAG,
    "NDriverFlag": DRIVER_FLAG,
    "NTyreCompound": {0: "UNKNOWN", **{v: k for k, v in COMPOUNDS.items()}},
    "NDRSOpen": {0: "CLOSED", 1: "OPEN"},
    "NBrake": {0: "OFF", 1: "ON"},
    "NRainfall": {0: "DRY", 1: "RAIN"},
    **{f: {0: "NO", 1: "YES"} for f in ("NFlagGreen", "NFlagYellow", "NFlagDoubleYellow", "NFlagSC",
                                       "NFlagVSC", "NFlagRed", "NFlagChequered", "NFlagBlue",
                                       "NOnTrack", "NInPitLane", "NPitStopped", "NInLap", "NOutLap")},
    "NCarStatus": {0: "NO DATA", 1: "ON TRACK", 2: "OUT LAP", 3: "IN LAP", 4: "PIT LANE", 5: "PIT STOP"},
}
DRIVER_FLAG_HOLD_S = {1: 5, 2: 10, 3: 60, 4: 1e9}
DRS_OPEN = {10, 12, 14}
SESSION_NUMBER = {"Race": "R", "Sprint": "S", "Qualifying": "Q", "Sprint Qualifying": "SQ",
                  "Sprint Shootout": "SQ", "Practice 1": "FP1", "Practice 2": "FP2", "Practice 3": "FP3",
                  "Day 1": "T1", "Day 2": "T2", "Day 3": "T3"}
# F1-style short circuit names (OpenF1 circuit_short_name -> name used in paddock / timing)
CIRCUIT_SHORT = {"Spa-Francorchamps": "Spa", "Yas Marina Circuit": "Yas Marina", "Monte Carlo": "Monaco",
                 "Catalunya": "Barcelona", "Marina Bay": "Singapore", "Hermanos Rodriguez": "Mexico City",
                 "Autodromo Hermanos Rodriguez": "Mexico City", "Albert Park": "Melbourne",
                 "Circuit of the Americas": "Austin", "Gilles-Villeneuve": "Montreal"}
# Race initials where one country hosts several races (otherwise OpenF1 country_code: BEL, JPN...)
RACE_CODE = {"Miami": "MIA", "Las Vegas": "LVG", "Austin": "USA", "Imola": "EMI", "Monza": "ITA",
             "Madring": "MAD", "Catalunya": "ESP"}
# Team -> 3-letter code (matched on a substring of OpenF1 team_name, first match wins)
TEAM_CODE = [("Red Bull Racing", "RBR"), ("Racing Bulls", "VRB"), ("RB F1", "VRB"), ("Visa Cash App", "VRB"),
             ("McLaren", "MCL"), ("Ferrari", "FER"), ("Mercedes", "MER"), ("Aston Martin", "AMR"),
             ("Alpine", "ALP"), ("Williams", "WIL"), ("Haas", "HAA"), ("Sauber", "SAU"), ("Audi", "AUD"),
             ("Cadillac", "CAD"), ("AlphaTauri", "AT"), ("Alfa Romeo", "ALF")]


def team_code(team_name):
    t = str(team_name or "")
    if t.strip() == "RB":
        return "VRB"
    return next((code for key, code in TEAM_CODE if key.lower() in t.lower()), t[:3].upper() or "UNK")


def get(endpoint, cache=True, **params):
    """GET with on-disk cache (historical data never changes) and rate-limit retries.
    cache=False for listings that grow over time (meetings/sessions of the current year)."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    key = hashlib.md5(f"{endpoint}{sorted(params.items())}".encode()).hexdigest()
    path = os.path.join(CACHE_DIR, f"{endpoint}_{key}.pkl")
    if cache and os.path.exists(path):
        with open(path, "rb") as f:
            return pickle.load(f)
    for attempt in range(12):
        _throttle()
        r = requests.get(f"{BASE}/{endpoint}", params=params, timeout=120)
        if r.status_code == 429:
            # Free tier is rate limited: honour Retry-After, else back off up to a minute
            try:
                wait = float(r.headers.get("Retry-After", ""))
            except ValueError:
                wait = min(60.0, 5.0 * (attempt + 1))
            log.info("OpenF1 rate limit hit - waiting %.0f s (%s)", wait, endpoint)
            time.sleep(wait)
            continue
        if r.status_code == 404:  # OpenF1 returns 404 for "no results"
            df = pd.DataFrame()
            break
        r.raise_for_status()
        df = pd.DataFrame(r.json())
        break
    else:
        r.raise_for_status()
    with open(path, "wb") as f:
        pickle.dump(df, f)
    return df


def to_ns(values):
    # as_unit("ns"): pandas 3 parses to microseconds by default, pandas 2 to nanoseconds
    return pd.to_datetime(pd.Series(values), format="ISO8601", utc=True).dt.as_unit("ns").astype("int64").to_numpy()


def resample(t, v, grid, mode="linear", max_gap_s=2.0):
    """Put (t, v) onto grid. linear: interpolate, invalid across gaps > max_gap.
    hold: last value, invalid if older than max_gap."""
    out = np.full(len(grid), np.nan)
    ok = ~np.isnan(v)
    t, v = t[ok], v[ok]
    if len(t) == 0:
        return out
    idx = np.searchsorted(t, grid, side="right") - 1
    has = idx >= 0
    i = np.clip(idx, 0, len(t) - 1)
    if mode == "hold":
        age = (grid - t[i]) / 1e9
        return np.where(has & (age <= max_gap_s), v[i], np.nan)
    inside = has & (idx < len(t) - 1)
    i2 = np.clip(idx, 0, max(len(t) - 2, 0))
    gap = (t[np.minimum(i2 + 1, len(t) - 1)] - t[i2]) / 1e9
    return np.where(inside & (gap <= max_gap_s), np.interp(grid, t, v), np.nan)


def smooth(v, sigma):
    """Gaussian smoothing that tolerates NaN gaps."""
    from scipy.ndimage import gaussian_filter1d
    nan = np.isnan(v)
    if nan.all():
        return v
    x = np.arange(len(v))
    out = gaussian_filter1d(np.interp(x, x[~nan], v[~nan]), sigma)
    out[nan] = np.nan
    return out


class OpenF1Session:
    def __init__(self, year=None, country=None, session_name=None, drivers="VER", laps=None, hz=10.0,
                 session_key=None):
        """Pick the session by session_key (unambiguous), or by year + country + session name
        (takes the first match - ambiguous where a country hosts several races in a year)."""
        if session_key:
            s = get("sessions", session_key=int(session_key))
        else:
            s = get("sessions", year=year, country_name=country, session_name=session_name)
        if s.empty:
            raise ValueError(f"No OpenF1 session for {session_key or f'{year} {country} {session_name}'}")
        self.info = s.iloc[0]
        self.session_key = int(self.info.session_key)
        self.meeting = get("meetings", meeting_key=int(self.info.meeting_key)).iloc[0]
        self.hz = hz
        self.interval_ns = int(round(1e9 / hz))

        dr = get("drivers", session_key=self.session_key).drop_duplicates("driver_number")
        if drivers != "all":
            wanted = {d.strip().upper() for d in str(drivers).split(",")}
            dr = dr[dr.driver_number.astype(str).isin(wanted) | dr.name_acronym.isin(wanted)]
        if dr.empty:
            raise ValueError(f"No matching drivers for '{drivers}'")
        self.drivers = dr.sort_values("driver_number").reset_index(drop=True)

        self.laps = get("laps", session_key=self.session_key)
        self.laps = self.laps[self.laps.date_start.notna()].sort_values(["driver_number", "lap_number"])
        self.pit = get("pit", session_key=self.session_key)
        self.stints = get("stints", session_key=self.session_key)
        self.weather = get("weather", session_key=self.session_key)
        self.race_control = get("race_control", session_key=self.session_key)

        # Time window: laps lo..hi COMPLETE for every selected driver - from the first selected
        # driver starting lap lo to the last selected driver finishing lap hi. Lap 0 = from the
        # start of the session (out lap / formation lap before lap 1). Else whole session.
        if laps:
            lo, hi = (int(x) for x in (laps.split("-") if "-" in laps else (laps, laps)))
            starts, ends, missing = [], [], []
            for _, d in self.drivers.iterrows():
                dl = self.driver_laps(d.driver_number)
                sel = dl[(dl.lap_number >= lo) & (dl.lap_number <= hi)]
                if sel.empty:
                    missing.append(d.name_acronym)
                    continue
                starts.append(pd.to_datetime(sel.date_start.iloc[0], format="ISO8601", utc=True))
                last = sel.iloc[-1]
                ends.append(pd.to_datetime(last.date_start, format="ISO8601", utc=True) + pd.Timedelta(
                    seconds=float(last.lap_duration) if pd.notna(last.lap_duration) else 150))
            if not starts:
                raise ValueError(f"No selected driver has laps {laps}")
            if missing:
                log.warning("No laps %s for %s (retired / not started) - window set by the others",
                            laps, ", ".join(missing))
            t0, t1 = min(starts) - pd.Timedelta(seconds=3), max(ends) + pd.Timedelta(seconds=3)
            if lo <= 0:
                t0 = pd.to_datetime(self.info.date_start, format="ISO8601", utc=True)
        else:
            t0 = pd.to_datetime(self.info.date_start, format="ISO8601", utc=True)
            t1 = pd.to_datetime(self.info.date_end, format="ISO8601", utc=True)
        self.t0, self.t1 = t0, t1
        start = int(t0.as_unit("ns").value // self.interval_ns * self.interval_ns)
        n = int((t1.as_unit("ns").value - start) // self.interval_ns) + 1
        self.grid = start + np.arange(n, dtype=np.int64) * self.interval_ns

    # ------------------------------------------------------------------ metadata
    def driver_laps(self, number):
        return self.laps[self.laps.driver_number == number]

    def parameters(self):
        return [Parameter(f"{name}:OpenF1", name, u, d, lo, hi, self.hz, fmt, ENUM_LABELS.get(name))
                for name, (u, d, lo, hi, fmt) in SIGNALS.items()]

    # ---- F1-style naming: "Belgian GP", "Spa", "R", "NOR", "MCL" -----------------------
    @property
    def gp(self):
        return str(self.meeting.meeting_name).replace("Grand Prix", "GP").strip()

    @property
    def circuit(self):
        c = str(self.info.circuit_short_name)
        return CIRCUIT_SHORT.get(c, c.replace(" Circuit", ""))

    @property
    def session_code(self):
        return SESSION_NUMBER.get(self.info.session_name, str(self.info.session_name))

    @property
    def run_type_number(self):
        """Split the session code into run type + run number: FP2 -> ('FP', '2'), Q -> ('Q', '1')."""
        import re
        m = re.fullmatch(r"([A-Z]+?)(\d*)", self.session_code)
        return (m.group(1), m.group(2) or "1") if m else (self.session_code, "1")

    @property
    def race_code(self):
        """3-letter race initials: country code, unless the country hosts several races."""
        c = str(self.info.circuit_short_name)
        return RACE_CODE.get(c, str(self.info.country_code or c[:3]).upper())

    def identifier(self, d):
        """ATLAS session identifier: ddmmyy_RACE_<RUNTYPE><RUNNUMBER>_DRIVER, e.g. '190726_BEL_R1_NOR'.
        """
        local = pd.to_datetime(self.info.date_start, format="ISO8601", utc=True) + pd.to_timedelta(
            self.info.gmt_offset)
        run_type, run_no = self.run_type_number
        return f"{local:%d%m%y}_{self.race_code}_{run_type}{run_no}_{d.name_acronym}"

    def weather_summary(self):
        if self.weather.empty or "rainfall" not in self.weather:
            return "Unknown"
        return "Wet" if (pd.to_numeric(self.weather.rainfall, errors="coerce") > 0).any() else "Dry"

    def session_details(self, d):
        """Values for the ATLAS session detail fields, F1 style."""
        local = pd.to_datetime(self.info.date_start, format="ISO8601", utc=True) + pd.to_timedelta(
            self.info.gmt_offset)
        return {
            "Driver": str(d.name_acronym),                       # NOR
            "Car": team_code(d.team_name),                       # MCL
            "Chassis Number": str(d.driver_number),              # 4
            "Circuit": self.circuit,                             # Spa
            "Date of Recording": local.strftime("%d/%m/%Y"),     # 19/07/2026
            "Session Name": self.run_type_number[0],             # run type: FP / Q / SQ / S / R / T
            "Session Number": self.run_type_number[1],           # run number: FP2 -> 2, R -> 1
            "Session Description": self.gp,                      # Belgian GP
            "Race/Test": "Test" if self.session_code.startswith("T") else "Race",
            "Weather": self.weather_summary(),                   # Dry / Wet
            "Unit Data Source": "OpenF1",
            "Extra Notes": f"OpenF1 session_key {self.session_key}",
        }

    # ------------------------------------------------------------------ signals
    def geo(self, signals):
        """Georeference transform for this circuit (fitted once, cached on disk)."""
        if not hasattr(self, "_geo"):
            self._geo = None
            x, y, v = signals["sCarX"], signals["sCarY"], signals["vCar"]
            ok = ~np.isnan(x) & ~np.isnan(y) & (np.nan_to_num(v) > 100)  # on track, not pit lane
            if ok.sum() < 500:
                log.warning("Not enough position data to georeference - no GPS signals")
                return None
            i = self.info
            try:
                self._geo = georeference(CACHE_DIR, int(i.circuit_key), [
                    f"Circuit {i.circuit_short_name}", f"{i.circuit_short_name}, {i.country_name}",
                    f"{i.location}, {i.country_name}"], np.column_stack([x[ok], y[ok]]))
            except Exception as e:
                log.warning("Georeferencing failed (%s) - no GPS signals", e)
        return self._geo

    def _fetch_windowed(self, endpoint, number):
        frames, t = [], self.t0 - pd.Timedelta(seconds=5)
        while t < self.t1 + pd.Timedelta(seconds=5):
            frames.append(get(endpoint, session_key=self.session_key, driver_number=int(number),
                              **{"date>": t.isoformat(), "date<": (t + CHUNK).isoformat()}))
            t += CHUNK
        frames = [f for f in frames if not f.empty]
        return pd.concat(frames, ignore_index=True).drop_duplicates("date").sort_values("date") \
            if frames else pd.DataFrame(columns=["date"])

    def driver_signals(self, d):
        """{signal name: np.ndarray aligned to self.grid} for one driver."""
        g, dt, num = self.grid, self.interval_ns / 1e9, int(d.driver_number)
        out = {k: np.full(len(g), np.nan) for k in SIGNALS}

        car = self._fetch_windowed("car_data", num)
        if len(car):
            t = to_ns(car.date)
            col = lambda c: car[c].astype(float).to_numpy()  # noqa: E731
            out["vCar"] = resample(t, col("speed"), g)
            out["nEngine"] = resample(t, col("rpm"), g)
            out["rThrottle"] = resample(t, col("throttle"), g)
            out["NBrake"] = resample(t, (col("brake") > 0).astype(float), g, "hold")
            out["NGear"] = resample(t, col("n_gear"), g, "hold")
            out["NDRS"] = resample(t, col("drs"), g, "hold")
            out["NDRSOpen"] = np.where(np.isnan(out["NDRS"]), np.nan, np.isin(out["NDRS"], list(DRS_OPEN)))

        loc = self._fetch_windowed("location", num)
        if len(loc):
            t = to_ns(loc.date)
            for c in "xyz":
                out[f"sCar{c.upper()}"] = resample(t, loc[c].astype(float).to_numpy() / 10, g)  # 1/10 m -> m

        # GPS for the Bing Map display (OpenF1 has none: georeference X/Y onto OSM track)
        geo = self.geo(out)
        if geo:
            out["aLatitude"], out["aLongitude"] = to_latlon(geo, out["sCarX"], out["sCarY"])

        # Accelerations from smoothed position / speed
        v = out["vCar"] / 3.6
        x, y = smooth(out["sCarX"], 0.4 / dt), smooth(out["sCarY"], 0.4 / dt)
        dx, dy = np.gradient(x), np.gradient(y)
        heading = np.unwrap(np.nan_to_num(np.arctan2(dy, dx)))
        yaw_rate = smooth(np.gradient(heading) / dt, 0.3 / dt)
        glat = np.where(np.hypot(dx, dy) > 0.05, v * yaw_rate, 0.0)
        glat[np.isnan(v) | np.isnan(x)] = np.nan
        # Accelerations in g (F1 convention, and what ATLAS's circuit generator expects for gLat).
        # Sign: positive gLat = RIGHT-hand corner (F1/ATLAS convention). Our heading rate is
        # counter-clockwise positive, so it is negated - unflipped, ATLAS generated Spa mirrored.
        out["gLat"] = np.clip(-glat / G, -6.5, 6.5)
        out["gLong"] = np.clip(np.gradient(smooth(v, 0.3 / dt)) / dt / G, -6.5, 6.5)

        # Lap-based signals
        dl = self.driver_laps(num)
        starts, numbers = to_ns(dl.date_start), dl.lap_number.to_numpy()
        k = np.searchsorted(starts, g, side="right") - 1
        in_lap = k >= 0
        kk = np.clip(k, 0, max(len(starts) - 1, 0))
        if len(starts):
            out["NLap"] = np.where(in_lap, numbers[kk], 0)
            out["tLapElapsed"] = np.where(in_lap, (g - starts[kk]) / 1e9, np.nan)
            step = np.nan_to_num(v) * dt
            cum = np.cumsum(step)
            first = np.r_[0, np.flatnonzero(np.diff(k)) + 1]
            base = np.repeat(cum[first] - step[first], np.diff(np.r_[first, len(cum)]))
            out["sLap"] = self._normalise_lap_distance(cum - base, k, starts)

            st = self.stints[self.stints.driver_number == num] if not self.stints.empty else []
            lapnum = out["NLap"]
            for _, s in (st.iterrows() if len(st) else []):
                m = (lapnum >= s.lap_start) & (lapnum <= (s.lap_end if pd.notna(s.lap_end) else 999))
                out["NTyreCompound"][m] = COMPOUNDS.get(str(s.compound).upper(), 0)
                age0 = s.tyre_age_at_start if pd.notna(s.tyre_age_at_start) else 0
                out["NTyreAge"][m] = age0 + lapnum[m] - s.lap_start

        # Timing (event based -> hold)
        pos = get("position", session_key=self.session_key, driver_number=num)
        if len(pos):
            pos = pos.sort_values("date")
            out["NRacePosition"] = resample(to_ns(pos.date), pos.position.astype(float).to_numpy(),
                                            g, "hold", max_gap_s=1e9)
        iv = get("intervals", session_key=self.session_key, driver_number=num)
        if len(iv):
            iv = iv.sort_values("date")
            t = to_ns(iv.date)
            for name, c in (("tGapToLeader", "gap_to_leader"), ("tInterval", "interval")):
                out[name] = resample(t, pd.to_numeric(iv[c], errors="coerce").to_numpy(dtype=float),
                                     g, "hold", max_gap_s=30)

        # Weather (session-wide, ~1/min)
        if not self.weather.empty:
            w = self.weather.sort_values("date")
            t = to_ns(w.date)
            for name, c, scale in (("TAir", "air_temperature", 1), ("TTrack", "track_temperature", 1),
                                   ("pAir", "pressure", 1e-3), ("rHumidity", "humidity", 1),
                                   ("vWind", "wind_speed", 1), ("aWindDirection", "wind_direction", 1),
                                   ("NRainfall", "rainfall", 1)):
                out[name] = resample(t, w[c].astype(float).to_numpy() * scale, g, "hold", max_gap_s=300)

        # Race control -> enum signals
        st = self._race_control_states()
        out["NTrackStatus"] = self._step(st["track"], default=1)
        out["NSectorFlag"] = self._step(st["sector_level"], default=0)
        out["NYellowSectors"] = self._step(st["sector_count"], default=0)
        drv = np.zeros(len(g))
        for t, code in st["driver"].get(num, []):
            m = (g >= t) & (g < t + DRIVER_FLAG_HOLD_S[code] * 1e9)
            drv[m] = np.maximum(drv[m], code)
        out["NDriverFlag"] = drv
        # One 0/1 signal per flag
        ts_, sec = out["NTrackStatus"], out["NSectorFlag"]
        out["NFlagSC"] = np.isin(ts_, (4, 5)).astype(float)
        out["NFlagVSC"] = np.isin(ts_, (2, 3)).astype(float)
        out["NFlagRed"] = (ts_ == 6).astype(float)
        out["NFlagChequered"] = (ts_ == 7).astype(float)
        out["NFlagYellow"] = (sec >= 1).astype(float)
        out["NFlagDoubleYellow"] = (sec >= 2).astype(float)
        out["NFlagGreen"] = ((ts_ == 1) & (sec == 0)).astype(float)
        out["NFlagBlue"] = (drv == 1).astype(float)

        # Car status: on track / out lap / in lap / pit lane / pit stop
        no_data = np.isnan(out["vCar"])
        in_pit = np.zeros(len(g), bool)
        in_lap = np.zeros(len(g), bool)
        out_lap = np.zeros(len(g), bool)
        stops_done = np.zeros(len(g))
        pits = self._pit_windows(num)
        lap_start = dict(zip(numbers, starts)) if len(starts) else {}
        for lap_n, (entry, exit_, _, _) in pits.items():
            in_pit |= (g >= entry) & (g < exit_)
            if lap_n in lap_start:
                in_lap |= (g >= lap_start[lap_n]) & (g < entry)
            nxt = starts[starts > exit_]
            out_lap |= (g >= exit_) & (g < (nxt[0] if len(nxt) else exit_ + 150e9))
            stops_done += g >= exit_
        if len(starts):
            out_lap |= g < starts[0]  # before the first lap: leaving the garage / formation lap
        stopped = in_pit & (np.nan_to_num(out["vCar"], nan=99.0) < 3)
        status = np.select([no_data, stopped, in_pit, in_lap, out_lap], [0, 5, 4, 3, 2], default=1)
        out["NCarStatus"] = status.astype(float)
        out["NOnTrack"] = ((~in_pit) & (~no_data)).astype(float)
        out["NInPitLane"] = in_pit.astype(float)
        out["NPitStopped"] = stopped.astype(float)
        out["NInLap"] = (in_lap & ~in_pit).astype(float)
        out["NOutLap"] = (out_lap & ~in_pit).astype(float)
        out["NPitStops"] = stops_done
        return out

    def _normalise_lap_distance(self, raw, k, starts):
        """Scale distance within each complete lap so every lap ends at the same length.

        Integrated speed gives each lap a slightly different length (tens of metres at Spa),
        while the ATLAS circuit display has one fixed length: without this the car runs out of
        track or jumps near the line. Each complete lap is scaled to one lap length shared by all
        drivers of the replay (median lap of the first driver processed), so every car reaches
        the line at the same sLap; partial laps (window edges) keep their raw distance.
        """
        g = self.grid
        lap_ids, ends = [], []
        for j in range(len(starts) - 1):
            m = k == j
            # complete = the grid covers the whole lap, from its start to the next lap's start
            if m.any() and g[0] <= starts[j] and g[-1] >= starts[j + 1]:
                lap_ids.append(j)
                ends.append(raw[m][-1])
        if not ends:
            return raw
        if getattr(self, "_lap_length", None) is None:
            self._lap_length = float(np.median(ends))
        length = self._lap_length
        out = raw.copy()
        for j, end in zip(lap_ids, ends):
            if end > 0:
                m = k == j
                out[m] = raw[m] * (length / end)
        return out

    # ------------------------------------------------------------------ race control
    def _step(self, changes, default):
        """[(t_ns, value)] state changes -> piecewise-constant array on the grid."""
        if not changes:
            return np.full(len(self.grid), float(default))
        t = np.array([c[0] for c in changes], dtype=np.int64)
        v = np.array([c[1] for c in changes], dtype=float)
        i = np.searchsorted(t, self.grid, side="right") - 1
        return np.where(i >= 0, v[np.clip(i, 0, None)], default)

    def _race_control_states(self):
        """Replay race control messages through a small state machine (cached).
        OpenF1 has no 'SC over' message: SC ENDING -> GREEN at the next lap start (restart),
        VSC ENDING -> GREEN after 15 s, unless another message changes the state first."""
        if hasattr(self, "_rc_states"):
            return self._rc_states
        out = {"track": [], "sector_level": [], "sector_count": [], "driver": {}}
        rc = self.race_control
        if rc.empty:
            self._rc_states = out
            return out
        rc = rc.sort_values("date")
        lap_starts = np.sort(to_ns(self.laps.date_start)) if len(self.laps) else np.array([], dtype=np.int64)
        items = []  # (t, kind, payload)
        for _, r in rc.iterrows():
            t = int(to_ns([r.date])[0])
            msg, cat = str(r.message).upper(), str(r.category)
            flag, scope = str(r.flag).upper(), str(r.scope)
            if cat == "SafetyCar" or "SAFETY CAR" in msg or "VSC" in msg:
                if "VIRTUAL" in msg or "VSC" in msg:
                    if "ENDING" in msg:
                        items += [(t, "track", 3), (t + 15_000_000_000, "auto_green", 3)]
                    elif "DEPLOYED" in msg:
                        items.append((t, "track", 2))
                elif "IN THIS LAP" in msg:
                    items.append((t, "track", 5))
                    nxt = lap_starts[lap_starts > t + 5_000_000_000]
                    if len(nxt):
                        items.append((int(nxt[0]), "auto_green", 5))
                elif "DEPLOYED" in msg:
                    items.append((t, "track", 4))
            elif cat == "Flag" and scope == "Track":
                code = {"GREEN": 1, "CLEAR": 1, "RED": 6, "CHEQUERED": 7}.get(flag)
                if code:
                    items.append((t, "track", code))
                if code == 1:
                    items.append((t, "sector_reset", None))
            elif cat == "Flag" and scope == "Sector" and pd.notna(r.sector):
                level = 2 if "DOUBLE" in flag else 1 if flag == "YELLOW" else 0
                items.append((t, "sector", (int(r.sector), level)))
            elif cat == "Flag" and pd.notna(r.driver_number):
                code = {"BLUE": 1, "BLACK AND WHITE": 2, "BLACK AND ORANGE": 3, "BLACK": 4}.get(flag)
                if code:
                    out["driver"].setdefault(int(r.driver_number), []).append((t, code))
        track, sectors = 1, {}
        for t, kind, p in sorted(items, key=lambda x: x[0]):
            if kind == "track":
                track = p
            elif kind == "auto_green" and track == p:
                track = 1
            elif kind == "sector_reset":
                sectors.clear()
            elif kind == "sector":
                s, level = p
                if level:
                    sectors[s] = level
                else:
                    sectors.pop(s, None)
            out["track"].append((t, track))
            out["sector_level"].append((t, max(sectors.values(), default=0)))
            out["sector_count"].append((t, len(sectors)))
        self._rc_states = out
        return out

    # ------------------------------------------------------------------ markers
    def _pit_windows(self, num):
        """{in-lap number: (entry_ns, exit_ns, lane_s, stop_s)}.
        OpenF1 pit.date = pit EXIT (verified on the 80 km/h limiter); entry = exit - lane_duration."""
        pits = {}
        if not self.pit.empty:
            for _, p in self.pit[self.pit.driver_number == num].iterrows():
                exit_ns = int(to_ns([p.date])[0])
                lane = p.lane_duration if pd.notna(p.lane_duration) else p.pit_duration
                entry_ns = exit_ns - int(float(lane) * 1e9) if pd.notna(lane) else exit_ns
                pits[int(p.lap_number)] = (entry_ns, exit_ns, lane, p.stop_duration)
        return pits

    def driver_markers(self, d):
        """[(ts_ns, label, type, description)] for one driver, sorted, inside the grid.

        Lap triggers follow ATLAS naming: Out Lap / Lap N / In Lap / Pit Lane.
        OpenF1 pit: date = pit EXIT, entry = date - lane_duration, lap_number = the in-lap.
        The timing-line crossing during a stop is inside the pit lane, so it is replaced by
        Pit Lane (entry) and Out Lap (exit) triggers.
        """
        num = int(d.driver_number)
        m = []
        pits = self._pit_windows(num)

        for _, lap in self.driver_laps(num).iterrows():
            n, ts = int(lap.lap_number), to_ns([lap.date_start])[0]
            dur = f"{lap.lap_duration:.3f}s" if pd.notna(lap.lap_duration) else "n/a"
            if n - 1 in pits:
                continue  # line crossed inside the pit lane
            label = "In Lap" if n in pits else f"Lap {n}"
            m.append((ts, label, "Lap Trigger", f"{d.name_acronym} lap {n} ({dur})"))
        for n, (entry, exit_, lane, stop) in pits.items():
            m.append((entry, "Pit Lane", "Lap Trigger", f"Pit entry, lap {n}, lane {lane}s, stop {stop}s"))
            m.append((exit_, "Out Lap", "Lap Trigger", f"Pit exit, lap {n + 1}"))

        lo, hi = self.grid[0], self.grid[-1]
        laps_in = sorted(x for x in m if lo <= x[0] <= hi)
        # Full-session replay: car leaves the garage before lap 1 -> starts on an Out Lap
        if not laps_in or laps_in[0][0] > lo + 5e9:
            laps_in.insert(0, (int(lo + self.interval_ns), "Out Lap", "Lap Trigger", "Session start"))
        # Markers are lap triggers only; race control is carried by the
        # NTrackStatus / NSectorFlag / NDriverFlag / NFlag* signals.
        return laps_in
