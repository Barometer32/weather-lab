"""Equidistant three-airport estimates from official Minnesota METARs."""
from datetime import datetime, timedelta
from itertools import combinations
from math import floor
from statistics import mean

METRO = ("KFCM", "KMIC", "KMSP")
SNAPSHOT_NAME = "expmetar"
SNAPSHOT_KEY = f"live/{SNAPSHOT_NAME}.json"
PLOT_METHOD = "surrounding-triplets-v1"
EARTH_MILES = 3958.76
MAX_RADIUS_MILES = 100


def report_rank(row):
    from app import receipt_timestamp
    return row["time"], receipt_timestamp(row)


def overrides(history, reports, now):
    """Retain only reports that differ from the main :45–:59 selection."""
    from app import iso, routine_hour

    selected = {(frame["hour"], row["station"]): row
                for frame in history for row in frame["stations"]}
    hours = {frame["hour"] for frame in history}
    result = {}
    for row in reports:
        stamp = datetime.fromisoformat(row["time"])
        label = routine_hour({
            "metarType": row["reportType"], "obsTime": stamp.timestamp(),
            "rawOb": row.get("rawOb", ""),
        }, now, first_minute=40)
        if label is None or (hour := iso(label)) not in hours:
            continue
        key = hour, row["station"]
        previous = result.get(key, selected.get(key))
        if previous is None or report_rank(row) > report_rank(previous):
            result[key] = row
    return list(result.values())


def triangles(sites):
    """Build nearby triplets that enclose their spherical circumcenters."""
    import numpy as np
    from scipy.spatial import Delaunay, QhullError

    codes = sorted(sites)
    if len(codes) < 3:
        return []
    lat, lon = np.radians([sites[code] for code in codes]).T
    xyz = np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))
    origin = xyz.mean(axis=0)
    origin /= np.linalg.norm(origin)
    east = np.cross([0, 0, 1], origin)
    east /= np.linalg.norm(east)
    north = np.cross(origin, east)
    xy = np.column_stack((xyz @ east, xyz @ north)) / (1 + xyz @ origin)[:, None]

    def point(indices):
        vertices = xyz[list(indices)]
        a, b, c = vertices
        center = np.cross(b - a, c - a)
        norm = np.linalg.norm(center)
        if norm < 1e-12:
            return None
        center /= norm
        if center @ a < 0:
            center *= -1
        # Each directed great-circle edge must face the center the same way.
        # A mixed sign means the airports sit to one side of the plot.
        sides = np.cross(vertices, np.roll(vertices, -1, axis=0)) @ center
        if not (min(sides) > 1e-12 or max(sides) < -1e-12):
            return None
        radius = EARTH_MILES * np.arctan2(np.linalg.norm(np.cross(a, center)), a @ center)
        if radius > MAX_RADIUS_MILES:
            return None
        lat = np.degrees(np.arcsin(center[2]))
        lon = np.degrees(np.arctan2(center[1], center[0]))
        return float(lat), float(lon), float(radius)

    try:
        groups = {tuple(sorted(indices)) for indices in Delaunay(xy).simplices}
    except QhullError:
        groups = set()
    if all(code in sites for code in METRO):
        groups.add(tuple(codes.index(code) for code in METRO))
    points = {group: center for group in sorted(groups) if (center := point(group))}
    covered = {index for group in points for index in group}
    # Nearby alternatives can cover an airport whose triangulation misses the
    # interior rule. Keep it unplotted if no local triplet surrounds a center.
    for index in sorted(set(range(len(codes))) - covered):
        if index in covered:
            continue
        nearby = [int(i) for i in np.argsort(-(xyz @ xyz[index])) if i != index][:8]
        candidates = [(center, group) for left, right in combinations(nearby, 2)
                      if (center := point(group := tuple(sorted((index, left, right)))))]
        if candidates:
            center, group = min(candidates, key=lambda item: (item[0][2], item[1]))
            points[group] = center
            covered.update(group)
    return [(tuple(codes[index] for index in group), center) for group, center in points.items()]


def prepare(data, catalog):
    from app import iso, metar_precision, valid_dewpoint, valid_number, wind_mean

    selected_hours = [frame for frame in data["history"] if frame["stations"]][-4:]
    extras = {}
    for row in data.get("experimentReports", []):
        hour = (datetime.fromisoformat(row["time"]) + timedelta(hours=1)).replace(
            minute=0, second=0, microsecond=0)
        extras.setdefault(iso(hour), {})[row["station"]] = row
    history = []
    for frame in selected_hours:
        rows = {row["station"]: row for row in frame["stations"]}
        rows.update(extras.get(frame["hour"], {}))
        reports = {}
        for code, row in rows.items():
            if code not in catalog or row["reportType"] != "METAR":
                continue
            row = metar_precision(row)
            if (valid_number(row.get("temp"), -90, 60) and valid_dewpoint(row)
                    and valid_number(row.get("wspd"), 0, 200)):
                reports[code] = row
        sites = {code: catalog[code] for code in reports}
        plots = []
        for codes, (lat, lon, radius) in triangles(sites):
            rows = [reports[code] for code in codes]
            wind = wind_mean(rows, speed_digits=8)
            wind["speedMph"] = floor(wind["speedMph"] + .5)
            plots.append({
                "station": "-".join(codes), "lat": lat, "lon": lon, "radiusMiles": round(radius, 1),
                "isMetro": codes == METRO,
                "tempF": floor(mean(row["temp"] for row in rows) * 9 / 5 + 32.5),
                "dewpointF": floor(mean(row["dewp"] for row in rows) * 9 / 5 + 32.5),
                "wind": wind, "reports": [{"station": code, "time": row["time"],
                                          "lat": sites[code][0], "lon": sites[code][1]}
                                         for code, row in zip(codes, rows)],
            })
        if plots:
            history.append({"hour": frame["hour"], "plots": plots})
    return {"history": history, "checkedAt": data["checkedAt"], "plotMethod": PLOT_METHOD}
