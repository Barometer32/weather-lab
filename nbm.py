"""NOAA NBM CONUS grids. Retain only the cell nearest the Hopkins NWS point."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import logging
from math import atan2, cos, degrees, hypot, radians, sin
from statistics import mean, median
import threading
import time
from zoneinfo import ZoneInfo

import requests
from nws_forecast import LATITUDE, LONGITUDE

CENTRAL = ZoneInfo("America/Chicago")
HOUR = timedelta(hours=1)
KEY = "live/nbm-hopkins-v1.json"
PENDING = "live/nbm-hopkins-pending-v1.json"
ROOT = "https://noaa-nbm-grib2-pds.s3.amazonaws.com/"
LOCK = threading.Lock()
LOG = logging.getLogger(__name__)
CLIENT = threading.local()


def iso(t):
    return t.isoformat().replace("+00:00", "Z")


def url(run, lead):
    return ROOT + f"blend.{run:%Y%m%d/%H}/core/blend.t{run:%H}z.core.f{lead:03}.co.grib2"


def read(path, bounds=None):
    if not hasattr(CLIENT, "http"):
        CLIENT.http = requests.Session()
        CLIENT.http.headers["User-Agent"] = "Weather-Lab (https://github.com/Barometer32/weather-lab)"
    headers = {"Range": "bytes=%d-%d" % bounds} if bounds else {}
    with CLIENT.http.get(path, headers=headers, timeout=(6, 9), stream=True) as response:
        response.raise_for_status()
        if bounds:
            if response.status_code != 206 or not response.headers.get("Content-Range", "").startswith(
                    "bytes %d-%d/" % bounds):
                raise ValueError("Unexpected NBM response range")
        return response.content


@lru_cache(maxsize=2)
def grid_cell(geometry):
    from pyproj import Proj
    nx, ny, scan, lat, lon, lat1, lat2, meridian, dx, dy, radius = geometry
    if scan != 80 or (nx, ny) != (2345, 1597):
        raise ValueError("Unexpected NBM CONUS grid")
    project = Proj(proj="lcc", lat_1=lat1, lat_2=lat2, lon_0=meridian, R=radius)
    x0, y0 = project(lon, lat)
    x, y = project(LONGITUDE, LATITUDE)
    i, j = round((x-x0)/dx), round((y-y0)/dy)
    if not (0 <= i < nx and 0 <= j < ny):
        raise ValueError("Hopkins is outside the NBM grid")
    return j*nx+i


def decode(blob, run, valid):
    import eccodes as ec
    if blob[:4] != b"GRIB" or int.from_bytes(blob[8:16], "big") != len(blob) or blob[-4:] != b"7777":
        raise ValueError("Incomplete GRIB message")
    with LOCK:  # Keep just one decompressed field in memory at a time.
        m = ec.codes_new_from_message(blob)
        try:
            def get(k):
                return ec.codes_get(m, k)
            if (get("dataDate"), get("dataTime"), get("validityDate"), get("validityTime")) != (
                    int(run.strftime("%Y%m%d")), run.hour*100, int(valid.strftime("%Y%m%d")), valid.hour*100):
                raise ValueError("Wrong NBM cycle or forecast time")
            geometry = tuple(get(k) for k in ("Nx","Ny","scanningMode","latitudeOfFirstGridPointInDegrees",
                             "longitudeOfFirstGridPointInDegrees","Latin1InDegrees","Latin2InDegrees",
                             "LoVInDegrees","DxInMetres","DyInMetres","radius"))
            value = ec.codes_get_double_element(m, "values", grid_cell(geometry))
            return None if value == get("missingValue") else value
        finally:
            ec.codes_release(m)


def inventory(index, run, lead):
    lines = [line.split(":") for line in index.decode("ascii").splitlines()]
    result = {}
    for parts, after in zip(lines, lines[1:]):
        _, start, cycle, code, level, step, *extra = parts
        if cycle != run.strftime("d=%Y%m%d%H"):
            raise ValueError("Wrong NBM index")
        name = None
        if code == "APCP" and level == "surface" and extra[0] == "prob >0.254":
            for span in (1, 6, 12):
                if step == f"{lead-span}-{lead} hour acc fcst":
                    name = f"P{span:02}"
        elif not any(extra):
            if code == "TCDC" and level == "surface":
                name = "SKY"
            elif code == "CEIL" and level == "cloud ceiling":
                name = "CIG"
            elif code in ("WIND","WDIR","GUST") and level == "10 m above ground":
                name = code
            elif code in ("TMP","TMIN","TMAX") and level == "2 m above ground":
                name = code
            elif code == "ASNOW" and step == f"{lead-6}-{lead} hour acc fcst":
                name = "snow"
        if name:
            result[name] = (int(start), int(after[1])-1)
    return result


def plan(run):
    # Sample both halves of each 00/12 UTC period. Fetch period extrema
    # and accumulated probabilities only at their actual ending times.
    # One spare period keeps the 7-day window full across run boundaries.
    first = run.replace(hour=run.hour//12*12)
    result = {}
    for i in range(15):
        left = first + i*12*HOUR
        for offset in (3, 6, 9, 12):
            valid = left + offset*HOUR
            lead = int((valid-run)/HOUR)
            if lead <= 0:
                continue
            keys = []
            if offset in (3, 9) or lead <= 12:
                keys += ["SKY", "WIND", "WDIR", "GUST"]
                if lead <= 84:
                    keys += ["CIG"]
            if lead <= 12:
                keys += ["TMP", "P01"]
            if offset in (6, 12) and lead >= 6:
                keys += ["P06"]
            if offset == 12 and lead >= 12:
                keys += ["TMAX" if left.hour else "TMIN", "P12"]
            if keys:
                result[str(lead)] = keys
    return result


def get_point(run, lead, keys, row, deadline):
    path = url(run, lead)
    valid = run+lead*HOUR
    fields = inventory(read(path+".idx"), run, lead)
    for name in keys:
        if name in row:
            continue
        if time.monotonic() > deadline:
            return
        if name not in fields and name in ("CIG","P01","P06","snow"):
            row[name] = None
            continue
        value = decode(read(path, fields[name]), run, valid)
        if name == "CIG":
            value = round(value/0.3048) if value is not None and 0 <= value < 25000 else None
        elif value is None:
            raise ValueError(f"Missing {name}")
        elif name in ("TMP", "TMIN", "TMAX"):
            value = round((value-273.15)*1.8+32, 1)
            if not -120 <= value <= 140:
                raise ValueError("Invalid temperature")
        elif name in ("WIND", "GUST"):
            value = round(value*2.236936)
        elif name.startswith("P") or name == "SKY":
            if not 0 <= value <= 100:
                raise ValueError("Invalid percent")
        row[name] = value
    if (row.get("P06") or 0) >= 10 and "snow" not in row and "snow" in fields and time.monotonic() < deadline:
        row["snow"] = (decode(read(path, fields["snow"]), run, valid) or 0) >= 0.00254


def collect(store, now, budget=32):
    latest = store.read_json(KEY) or {}
    hour = now.replace(minute=0, second=0, microsecond=0)
    pending = store.read_json(PENDING) or {}
    for age in range(5):
        run = hour - age*HOUR
        if latest.get("initializedAt", "") >= iso(run):
            return
        work = plan(run)
        if pending.get("initializedAt") == iso(run):
            break
        try:
            read(url(run, int(max(work, key=int)))+".idx")
        except requests.HTTPError as error:
            if error.response.status_code == 404:
                continue
            raise
        pending = {"initializedAt":iso(run), "points":{}}
        break
    else:
        return
    points = pending["points"]
    todo = [(lead,keys) for lead,keys in work.items() if not set(keys) <= points.get(lead,{}).keys()]
    deadline = time.monotonic()+budget

    def fetch(pair):
        if time.monotonic() >= deadline:
            return
        lead, keys = pair
        try:
            get_point(run, int(lead), keys, points.setdefault(lead,{}), deadline)
        except Exception as error:
            LOG.warning("NBM %s f%s: %s", iso(run), lead, error)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(fetch, todo))
    if any(not set(keys) <= points.get(lead,{}).keys() for lead,keys in work.items()):
        store.write_json(PENDING, pending)
        return
    pending.update(checkedAt=iso(now))
    if len(forecast(pending, now)["periods"]) != 14:
        raise ValueError("Incomplete NBM forecast")
    store.update_json(KEY, lambda prior: prior if prior and prior["initializedAt"] >= iso(run) else pending)


def bearing(angles):
    if not angles:
        return None
    x = sum(cos(radians(a)) for a in angles)
    y = sum(sin(radians(a)) for a in angles)
    return degrees(atan2(y, x)) % 360 if hypot(x, y) > 0.2*len(angles) else None


def sky_label(percent, day):
    if percent < 13:
        return "sunny" if day else "clear"
    if percent < 38:
        return "mostly sunny" if day else "mostly clear"
    if percent < 63:
        return "partly cloudy"
    return "mostly cloudy" if percent < 88 else "cloudy"


def sky_text(rows, first, second, day):
    if first and second:
        a, b = (mean(p["SKY"] for p in part) for part in (first, second))
        if abs(a-b) >= 20 and sky_label(a, day) != sky_label(b, day):
            early, late = ("in the morning", "in the afternoon") if day else ("in the evening", "overnight")
            return f"{sky_label(a, day).capitalize()} {early}, then {sky_label(b, day)} {late}."
    sky = sky_label(mean(p["SKY"] for p in rows), day)
    if len(rows) == 1:
        sky += " by evening" if day else " by morning"
    return sky.capitalize() + "."


def ceiling_text(rows, first, second, day):
    def height(part):
        heights = [p["CIG"] for p in part if p.get("CIG") is not None]
        if not heights or len(heights)*2 < len(part):
            return None
        value = median(heights)
        step = 100 if value < 3000 else 1000
        return int(value/step + 0.5)*step

    def feet(h):
        return f"{h:,} ft" if h else "below 100 ft"

    a, b = height(first), height(second)
    early, late = ("in the morning", "in the afternoon") if day else ("in the evening", "overnight")
    if a is not None and b is not None and abs(a-b) >= max(500, max(a,b)*0.35):
        trend = "lowering" if b < a else "rising"
        return f"Ceilings near {feet(a)}, {trend} to {feet(b)} {late}."
    if first and second and (a is None) != (b is None):
        return f"Ceilings near {feet(a)} {early}." if b is None else f"Ceilings near {feet(b)} {late}."
    h = height(rows)
    return f"Ceilings near {feet(h)}." if h is not None else ""



def wind_text(rows):
    speeds = [r["WIND"] for r in rows]
    low, high = min(speeds), max(speeds)
    gust = max(r["GUST"] for r in rows)
    if high <= 3 and gust < 15:
        return "Light winds."
    angle = bearing([r["WDIR"] for r in rows if r["WIND"] > 3])
    direction = "Variable" if angle is None else ("N","NE","E","SE","S","SW","W","NW")[int((angle+22.5)/45)%8]
    speed = f"{low}–{high}" if high-low >= 3 else f"around {round(mean(speeds))}"
    if low <= 2:
        speed = f"up to {high}"
    gusts = f", gusting to {gust} mph" if gust >= max(15, high+5) else ""
    return f"{direction} winds {speed} mph{gusts}."


def precip_text(rows, day):
    # P12 and P06 are probabilities for the interval ending at the given time.
    # A partial current period may only have shorter windows available.
    pop = rows[-1].get("P12")
    halves = [p["P06"] for p in rows if p.get("P06") is not None]
    qualifier = ""
    if pop is None:
        if halves:
            pop = halves[-1]
            qualifier = " in the afternoon" if day else " overnight"
        else:
            pop = max((r.get("P01") or 0 for r in rows), default=0)
            qualifier = " in a sampled hour"
    elif len(halves) == 2 and abs(halves[0]-halves[1]) >= 25:
        early, late = ("in the morning", "in the afternoon") if day else ("in the evening", "overnight")
        qualifier = ", mainly " + (early if halves[0] > halves[1] else late)
    if pop < 10:
        return ""
    snow = " Snow possible." if any(p.get("snow") for p in rows) else ""
    return f"{round(pop)}% chance of precipitation{qualifier}." + snow


def forecast(snapshot, now):
    run = datetime.fromisoformat(snapshot["initializedAt"])
    points = {run + int(lead)*HOUR: val for lead, val in snapshot["points"].items()}
    start = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = start.replace(hour=12 if start.hour >= 12 else 0)
    periods = []
    for i in range(14):
        left = start + i*12*HOUR
        mid, end = left + 6*HOUR, left + 12*HOUR
        day = left.hour == 12
        if end not in points:
            break
        samples = sorted((t,p) for t,p in points.items() if max(left, now) < t <= end)
        first = [p for t,p in samples if t <= mid and "SKY" in p]
        second = [p for t,p in samples if t > mid and "SKY" in p]
        rows = first + second
        if not rows:
            # Last few hours of an old run before a new run is published.
            rows = [p for t,p in sorted(points.items()) if left < t <= end and "SKY" in p][-1:]
        if not rows:
            break
        name = left.astimezone(CENTRAL).strftime("%A") + ("" if day else " Night")
        if not i:
            name = ("Today" if now < mid else "This Afternoon") if day else ("Tonight" if now < mid else "Overnight")
        elif left.astimezone(CENTRAL).date() == now.astimezone(CENTRAL).date():
            name = "Today" if day else "Tonight"
        temperature = points[end].get("TMAX" if day else "TMIN")
        remaining = [p["TMP"] for t,p in samples if "TMP" in p]
        if temperature is None or (not i and now >= left+HOUR and "TMP" in points[end]):
            temperature = (max if day else min)(remaining)
        parts = [sky_text(rows,first,second,day), ceiling_text(rows,first,second,day),
                 wind_text(rows), precip_text([p for t,p in samples],day)]
        periods.append({"name":name, "startTime":iso(left), "endTime":iso(end), "isDaytime":day,
                        "temperature":round(temperature), "detailedForecast":" ".join(filter(None, parts))})
    return {"initializedAt":iso(run), "checkedAt":snapshot["checkedAt"],
            "point":{"name":"Hopkins, MN","latitude":LATITUDE,"longitude":LONGITUDE},
            "stale":now-run > 3*HOUR, "periods":periods}
