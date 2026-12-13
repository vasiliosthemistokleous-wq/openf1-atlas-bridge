"""Georeference OpenF1 X/Y (local track frame) to GPS latitude/longitude.

OpenF1 has no GPS. We fit a 2D similarity transform (rotation, scale, translation, optional
mirror) from a car's X/Y path onto the real track centreline from OpenStreetMap
(highway=raceway ways near the circuit, karting excluded), using ICP from many starting angles.
The fitted transform is cached per circuit in cache/geo_<circuit_key>.json - you can also
hand-edit that file if a fit is ever wrong.

OSM data (c) OpenStreetMap contributors, ODbL. Nominatim/Overpass are called once per circuit.
"""
import json
import logging
import os

import numpy as np
import requests

log = logging.getLogger(__name__)
UA = {"User-Agent": "openf1-atlas-bridge/1.0 (OpenF1 to ATLAS telemetry bridge)"}
R_EARTH = 6378137.0
OVERPASS = ["https://overpass-api.de/api/interpreter",
            "https://overpass.private.coffee/api/interpreter",
            "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter"]


def _geocode(queries):
    for q in queries:
        r = requests.get("https://nominatim.openstreetmap.org/search",
                         params={"q": q, "format": "json", "limit": 1}, headers=UA, timeout=30)
        if r.ok and r.json():
            hit = r.json()[0]
            log.info("Geocoded '%s' -> %s, %s", q, hit["lat"], hit["lon"])
            return float(hit["lat"]), float(hit["lon"])
    raise RuntimeError(f"Could not geocode any of {queries}")


_FAILED: dict = {}  # circuit -> time of last Overpass failure (avoid re-waiting on every run)


def _raceway_lines(lat, lon, radius=4000):
    q = (f'[out:json][timeout:35];way["highway"="raceway"]["sport"!="karting"]'
         f'(around:{radius},{lat},{lon});out geom;')
    import time
    key = (round(lat, 3), round(lon, 3))
    if time.time() - _FAILED.get(key, 0) < 900:
        raise RuntimeError("Overpass failed for this circuit in the last 15 min - skipping")
    err = None
    for url in OVERPASS:  # one pass over the mirrors, fail fast
        try:
            r = requests.post(url, data={"data": q}, headers=UA, timeout=25)
            r.raise_for_status()
            r.json()
            break
        except (requests.RequestException, ValueError) as e:
            err = e
            log.info("Overpass %s failed (%s), trying next mirror", url.split("/")[2], str(e)[:80])
    else:
        _FAILED[key] = time.time()
        raise RuntimeError(f"all Overpass mirrors unavailable ({str(err)[:80]})")
    lines = [[(p["lat"], p["lon"]) for p in w["geometry"]] for w in r.json()["elements"]]
    if not lines:
        raise RuntimeError("No raceway geometry in OpenStreetMap near the circuit")
    return lines


def _to_local(lat, lon, lat0, lon0):
    e = np.radians(np.asarray(lon) - lon0) * R_EARTH * np.cos(np.radians(lat0))
    n = np.radians(np.asarray(lat) - lat0) * R_EARTH
    return np.column_stack([e, n])


def _densify(lines_xy, step=3.0):
    pts = []
    for line in lines_xy:
        for a, b in zip(line[:-1], line[1:]):
            k = max(1, int(np.hypot(*(b - a)) / step))
            pts.append(a + np.outer(np.arange(k) / k, b - a))
        pts.append(line[-1:])
    return np.vstack(pts)


def _umeyama(src, dst, scale_bounds=(0.0, np.inf)):
    """Similarity transform dst ~ s * R @ src + t (no reflection; reflection handled outside)."""
    mu_s, mu_d = src.mean(0), dst.mean(0)
    a, b = src - mu_s, dst - mu_d
    U, S, Vt = np.linalg.svd(b.T @ a / len(src))
    D = np.diag([1, np.sign(np.linalg.det(U @ Vt))])
    R = U @ D @ Vt
    s = np.trace(np.diag(S) @ D) / a.var(0).sum()
    s = float(np.clip(s, *scale_bounds))
    return s, R, mu_d - s * R @ mu_s


def _icp(P, Q, tree, theta, centre, iters=30):
    """Rigid ICP (scale fixed at 1: OpenF1 X/Y are 1/10 m), then a short refinement allowing
    +/-5 % scale. Letting scale float freely collapses onto clusters of extra OSM raceways."""
    c, s_ = np.cos(theta), np.sin(theta)
    R = np.array([[c, -s_], [s_, c]])
    s, t = 1.0, centre - (R @ P.T).T.mean(0)
    for it in range(iters + 10):
        X = s * (R @ P.T).T + t
        d, idx = tree.query(X)
        keep = d < max(3 * np.median(d), 5.0)
        s, R, t = _umeyama(P[keep], Q[idx[keep]], (1.0, 1.0) if it < iters else (0.95, 1.05))
    d, _ = tree.query(s * (R @ P.T).T + t)
    return float(np.median(d)), float(np.percentile(d, 95)), s, R, t


def fit(car_xy, lat0, lon0, lines):
    """car_xy: (N,2) metres in OpenF1 frame. Returns transform dict."""
    from scipy.spatial import cKDTree
    Q = _densify([_to_local([p[0] for p in l], [p[1] for p in l], lat0, lon0) for l in lines])
    tree = cKDTree(Q)
    P0 = car_xy[np.linspace(0, len(car_xy) - 1, min(1500, len(car_xy))).astype(int)]
    best = None
    # Start from the geocoded point and from the centroid of all OSM raceways
    for centre in (np.zeros(2), Q.mean(0)):
        for mirror in (False, True):
            P = P0 * [1, -1] if mirror else P0
            for theta in np.radians(np.arange(0, 360, 15)):
                med, p95, s, R, t = _icp(P, Q, tree, theta, centre)
                if best is None or med < best[0]:
                    best = (med, p95, s, R, t, mirror)
    med, p95, s, R, t, mirror = best
    log.info("Georeference fit: median %.1f m, p95 %.1f m, scale %.4f, rotation %.1f deg, mirror %s",
             med, p95, s, np.degrees(np.arctan2(R[1, 0], R[0, 0])), mirror)
    return {"lat0": lat0, "lon0": lon0, "scale": s, "R": R.tolist(), "t": t.tolist(),
            "mirror": mirror, "median_err_m": med, "p95_err_m": p95}


def to_latlon(geo, x, y):
    """OpenF1 X/Y in metres -> (lat, lon) degrees."""
    P = np.column_stack([x, y * (-1 if geo["mirror"] else 1)])
    E = geo["scale"] * (np.asarray(geo["R"]) @ P.T).T + np.asarray(geo["t"])
    lat = geo["lat0"] + np.degrees(E[:, 1] / R_EARTH)
    lon = geo["lon0"] + np.degrees(E[:, 0] / (R_EARTH * np.cos(np.radians(geo["lat0"]))))
    return lat, lon


def georeference(cache_dir, circuit_key, queries, car_xy):
    path = os.path.join(cache_dir, f"geo_{circuit_key}.json")
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    lat0, lon0 = _geocode(queries)
    geo = fit(car_xy, lat0, lon0, _raceway_lines(lat0, lon0))
    if geo["median_err_m"] > 12:
        # Don't cache a bad fit: no GPS this time, refit on the next run
        raise RuntimeError(f"fit too poor (median {geo['median_err_m']:.1f} m from OSM centreline)")
    os.makedirs(cache_dir, exist_ok=True)
    with open(path, "w") as f:
        json.dump(geo, f, indent=2)
    return geo
