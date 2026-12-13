"""Offline unit tests for the bridge core (no network, no Docker).

    .venv\\Scripts\\python -m pytest tests
"""
import os
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from bridge import geo  # noqa: E402
from bridge.atlas_writer import Parameter, _conversion  # noqa: E402
from bridge.openf1_source import (ENUM_LABELS, SIGNALS, OpenF1Session, resample,  # noqa: E402
                                  smooth, team_code)

S = 1_000_000_000  # 1 s in ns


# ---------------------------------------------------------------- resampling
def test_resample_linear_interpolates_between_samples():
    t = np.array([0, 1, 2]) * S
    v = np.array([0.0, 10.0, 20.0])
    grid = np.array([0.5, 1.5]) * S
    np.testing.assert_allclose(resample(t, v, grid.astype(np.int64)), [5.0, 15.0])


def test_resample_linear_marks_gaps_missing():
    t = np.array([0, 10]) * S                     # 10 s gap > default 2 s
    out = resample(t, np.array([0.0, 1.0]), (np.array([5]) * S).astype(np.int64))
    assert np.isnan(out).all()


def test_resample_hold_keeps_last_value_until_max_gap():
    t = np.array([0, 1]) * S
    v = np.array([3.0, 4.0])
    grid = (np.array([0.5, 1.5, 5.0]) * S).astype(np.int64)
    out = resample(t, v, grid, mode="hold", max_gap_s=2.0)
    assert out[0] == 3.0 and out[1] == 4.0 and np.isnan(out[2])


def test_smooth_keeps_nan_positions():
    v = np.array([1.0, 2.0, np.nan, 4.0, 5.0])
    out = smooth(v, 1.0)
    assert np.isnan(out[2]) and not np.isnan(out[[0, 1, 3, 4]]).any()


# ---------------------------------------------------------------- naming
@pytest.mark.parametrize("team,code", [
    ("Red Bull Racing", "RBR"), ("Racing Bulls", "VRB"), ("RB", "VRB"), ("McLaren", "MCL"),
    ("Ferrari", "FER"), ("Mercedes", "MER"), ("Aston Martin", "AMR"), ("Haas F1 Team", "HAA"),
    ("Kick Sauber", "SAU"), ("Audi", "AUD"), ("Cadillac", "CAD"), ("Williams", "WIL"), ("Alpine", "ALP"),
])
def test_team_codes(team, code):
    assert team_code(team) == code


def _fake_session(session_name, circuit="Spa-Francorchamps", country="BEL"):
    s = OpenF1Session.__new__(OpenF1Session)          # skip __init__ (no network)
    s.info = SimpleNamespace(session_name=session_name, date_start="2026-07-19T13:00:00+00:00",
                             gmt_offset="02:00:00", circuit_short_name=circuit, country_code=country)
    return s


@pytest.mark.parametrize("name,expected", [
    ("Race", "190726_BEL_R1_VER"), ("Practice 2", "190726_BEL_FP2_VER"),
    ("Qualifying", "190726_BEL_Q1_VER"), ("Sprint Qualifying", "190726_BEL_SQ1_VER"),
])
def test_session_identifier_format(name, expected):
    s = _fake_session(name)
    assert s.identifier(SimpleNamespace(name_acronym="VER")) == expected


def test_run_type_and_number():
    assert _fake_session("Practice 3").run_type_number == ("FP", "3")
    assert _fake_session("Race").run_type_number == ("R", "1")


def test_race_code_disambiguates_multi_race_countries():
    assert _fake_session("Race", circuit="Las Vegas", country="USA").race_code == "LVG"
    assert _fake_session("Race", circuit="Miami", country="USA").race_code == "MIA"
    assert _fake_session("Race", circuit="Suzuka", country="JPN").race_code == "JPN"


def test_circuit_short_names():
    assert _fake_session("Race").circuit == "Spa"
    assert _fake_session("Race", circuit="Monte Carlo").circuit == "Monaco"


# ---------------------------------------------------------------- signals / enums
def test_every_enum_has_a_signal_and_labels_are_strings():
    for name, labels in ENUM_LABELS.items():
        assert name in SIGNALS
        assert all(isinstance(k, int) and isinstance(v, str) for k, v in labels.items())


def test_accelerations_are_in_g():
    assert SIGNALS["gLat"][0] == "g" and SIGNALS["gLong"][0] == "g"


def test_text_conversion_sorted_and_complete():
    conv = _conversion("X_enum", {1: "YES", 0: "NO"})
    assert list(conv.input_values) == [0.0, 1.0] and list(conv.string_values) == ["NO", "YES"]


def test_parameter_identifiers_use_app_name():
    s = _fake_session("Race")
    s.hz = 10.0
    params = s.parameters()
    assert all(isinstance(p, Parameter) and p.identifier == f"{p.name}:OpenF1" for p in params)
    assert {"vCar", "gLat", "sLap", "aLatitude", "NFlagSC", "NCarStatus"} <= {p.name for p in params}


# ---------------------------------------------------------------- georeferencing
def test_geo_fit_recovers_rotation_and_offset():
    """Rotate/offset a synthetic 'track' and check the ICP fit puts it back within a metre."""
    th = np.linspace(0, 2 * np.pi, 400, endpoint=False)
    track = np.column_stack([800 * np.cos(th) + 200 * np.cos(3 * th), 500 * np.sin(th)])  # metres, local ENU
    ang = np.radians(37)
    R = np.array([[np.cos(ang), -np.sin(ang)], [np.sin(ang), np.cos(ang)]])
    car = (R.T @ (track - [120, -340]).T).T          # same shape in a rotated/shifted "OpenF1" frame
    lat0, lon0 = 50.43, 5.97
    lat, lon = geo.to_latlon({"lat0": lat0, "lon0": lon0, "scale": 1.0, "R": np.eye(2).tolist(),
                              "t": [0, 0], "mirror": False}, track[:, 0], track[:, 1])
    lines = [list(zip(lat, lon)) + [(lat[0], lon[0])]]
    fit = geo.fit(car, lat0, lon0, lines)
    assert fit["median_err_m"] < 1.0 and abs(fit["scale"] - 1) < 0.01 and not fit["mirror"]
    flat, flon = geo.to_latlon(fit, car[:, 0], car[:, 1])
    err = np.hypot(*(geo._to_local(flat, flon, lat0, lon0) - track).T)
    assert np.median(err) < 1.0


def test_lap_window_dataframe_helpers_parse_iso_dates():
    from bridge.openf1_source import to_ns
    ns = to_ns(["2026-07-19T13:00:00+00:00", "2026-07-19T13:00:01.500000+00:00"])
    assert ns[1] - ns[0] == 1_500_000_000
    assert pd.Timestamp(ns[0], tz="UTC").hour == 13


def test_lap_distance_normalised_to_one_length_per_replay():
    """Every complete lap ends at the same sLap, whatever the raw integrated distance."""
    s = OpenF1Session.__new__(OpenF1Session)
    s.grid = np.arange(0, 400) * (S // 10)                  # 40 s at 10 Hz
    starts = np.array([5, 15, 25, 35]) * S                  # laps of 10 s
    k = np.searchsorted(starts, s.grid, side="right") - 1
    raw = np.zeros(len(s.grid))
    for j, speed in enumerate([100.0, 103.0, 98.0]):        # metres per 0.1 s -> different lap lengths
        m = k == j
        raw[m] = np.arange(1, m.sum() + 1) * speed
    out = s._normalise_lap_distance(raw, k, starts)
    lap_ends = [out[k == j][-1] for j in range(3)]
    assert np.allclose(lap_ends, lap_ends[0])
    assert all(np.all(np.diff(out[k == j]) > 0) for j in range(3))   # still increasing within a lap
    np.testing.assert_array_equal(out[k == -1], raw[k == -1])        # before the first lap: untouched
