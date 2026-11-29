"""County-center estimates from official routine METARs."""
from datetime import datetime, timedelta
from functools import lru_cache
from heapq import nsmallest
from math import asin, cos, floor, radians, sin, sqrt
from pathlib import Path
from statistics import mean
import json

METRO = ("KFCM", "KMIC", "KMSP")
SNAPSHOT_NAME = "expmetar"
SNAPSHOT_KEY = f"live/{SNAPSHOT_NAME}.json"
PLOT_METHOD = "county-weighted-v1"
EARTH_MILES = 3958.76
HENNEPIN_FIPS = "27053"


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


@lru_cache(maxsize=1)
def county_centers():
    return json.loads(Path(__file__).with_name("mn_county_centers.json").read_text())


def metro_center(sites):
    """Keep the existing equidistant Hennepin location."""
    import numpy as np

    lat, lon = np.radians([sites[code] for code in METRO]).T
    a, b, c = np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))
    center = np.cross(b - a, c - a)
    center /= np.linalg.norm(center)
    if center @ a < 0:
        center *= -1
    radius = EARTH_MILES * np.arctan2(np.linalg.norm(np.cross(a, center)), a @ center)
    return float(np.degrees(np.arcsin(center[2]))), float(np.degrees(np.arctan2(center[1], center[0]))), float(radius)


def distance_miles(lat, lon, site):
    a, b, c, d = map(radians, (lat, lon, *site))
    h = sin((a - c) / 2) ** 2 + cos(a) * cos(c) * sin((b - d) / 2) ** 2
    return 2 * EARTH_MILES * asin(min(1, sqrt(h)))


def inverse_distance(distances):
    coincident = sum(distance == 0 for distance in distances)
    if coincident:
        return [int(distance == 0) / coincident for distance in distances]
    inverse = [1 / distance for distance in distances]
    total = sum(inverse)
    return [value / total for value in inverse]


def county_plot(county, sites, reports):
    from app import wind_mean

    lat, lon = county["lat"], county["lon"]
    is_metro = county["fips"] == HENNEPIN_FIPS
    if is_metro:
        if not all(code in sites for code in METRO):
            return None
        lat, lon, radius = metro_center(sites)
        codes, distances = METRO, (radius,) * 3
        weights = (1 / 3,) * 3
    else:
        nearest = nsmallest(3, ((distance_miles(lat, lon, site), code)
                               for code, site in sites.items()))
        distances, codes = zip(*nearest)
        weights = inverse_distance(distances)

    rows = [reports[code] for code in codes]
    wind = wind_mean(rows, speed_digits=8, weights=None if is_metro else weights)
    wind["speedMph"] = floor(wind["speedMph"] + .5)

    def temperature(field):
        values = [row[field] for row in rows]
        celsius = mean(values) if is_metro else sum(value * weight for value, weight in zip(values, weights))
        return floor(celsius * 9 / 5 + 32.5)

    return {
        "station": "-".join(codes) if is_metro else county["fips"],
        "countyId": county["fips"], "county": county["name"],
        "lat": lat, "lon": lon, "radiusMiles": round(max(distances), 1), "isMetro": is_metro,
        "tempF": temperature("temp"), "dewpointF": temperature("dewp"), "wind": wind,
        "reports": [{"station": code, "time": row["time"], "lat": sites[code][0], "lon": sites[code][1],
                     "distanceMiles": round(distance, 1), "weight": weight}
                    for code, row, distance, weight in zip(codes, rows, distances, weights)],
    }


def prepare(data, catalog):
    from app import iso, metar_precision, valid_dewpoint, valid_number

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
        sites = {}
        for code, row in rows.items():
            if row["reportType"] != "METAR":
                continue
            row = metar_precision(row)
            if (valid_number(row.get("temp"), -90, 60) and valid_dewpoint(row)
                    and valid_number(row.get("wspd"), 0, 200)):
                site = catalog.get(code)
                if site is None and valid_number(row.get("lat"), 40, 50) and valid_number(row.get("lon"), -100, -85):
                    site = (row["lat"], row["lon"])
                if site is not None:
                    reports[code] = row
                    sites[code] = site
        if len(sites) < 3:
            continue
        plots = [plot for county in county_centers() if (plot := county_plot(county, sites, reports))]
        if plots:
            history.append({"hour": frame["hour"], "plots": plots})
    return {"history": history, "checkedAt": data["checkedAt"], "plotMethod": PLOT_METHOD}
