"""NOAA NBM CONUS grids. Retain only the cell nearest the Hopkins NWS point."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import logging
from math import atan2, cos, degrees, hypot, radians, sin
from statistics import mean
import threading
import time
from zoneinfo import ZoneInfo

import requests
from nws_forecast import LATITUDE, LONGITUDE

CENTRAL = ZoneInfo("America/Chicago")
HOUR = timedelta(hours=1)
KEY = "live/nbm-hopkins-v2.json"
PENDING = "live/nbm-hopkins-pending-v2.json"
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
        elif code == "PTYPE" and level == "surface" and extra:
            name = {"prob >=1 <2": "rain", "prob >=5 <7": "snow",
                    "prob >=3 <4": "freezing rain", "prob >=8 <9": "sleet"}.get(extra[0])
        elif not any(extra):
            if code == "TCDC" and level == "surface":
                name = "SKY"
            elif code == "CEIL" and level == "cloud ceiling":
                name = "CIG"
            elif code == "CEIL" and level == "cloud base":
                name = "BASE"
            elif code in ("WIND","WDIR","GUST") and level == "10 m above ground":
                name = code
            elif code in ("TMP","TMIN","TMAX") and level == "2 m above ground":
                name = code
            elif code in ("APCP", "ASNOW") and level == "surface":
                for span in (1, 6):
                    if step == f"{lead-span}-{lead} hour acc fcst":
                        name = f"{code}{span}"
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
                    keys += ["CIG", "BASE"]
            if lead <= 12:
                keys += ["TMP"]
            if offset in (6, 12) and lead >= 6:
                keys += ["P06", "APCP6", "ASNOW6"]
            if offset == 12 and lead >= 12:
                keys += ["TMAX" if left.hour else "TMIN", "P12"]
            if keys:
                result[str(lead)] = keys
    # A partial first six-hour window must exclude hours that have elapsed.
    for lead in range(1, 13):
        keys = result.setdefault(str(lead), [])
        keys.extend(["P01", "APCP1", "ASNOW1"])
    for keys in result.values():
        if "APCP1" in keys or "APCP6" in keys:
            keys.append("phase")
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
        if name == "phase":
            # PTYPE is instantaneous. Use it only as supporting guidance for
            # wet intervals, never to partition a mixed liquid total.
            phases = {}
            if (max(row.get("P01") or 0, row.get("P06") or 0) >= 5 or
                    any(row.get(k) for k in ("APCP1","APCP6","ASNOW1","ASNOW6"))):
                for kind in ("rain", "snow", "freezing rain", "sleet"):
                    if kind in fields:
                        if time.monotonic() > deadline:
                            return
                        phases[kind] = decode(read(path, fields[kind]), run, valid) or 0
            row[name] = max(phases, key=phases.get) if max(phases.values(), default=0) >= 5 else None
            continue
        if name == "BASE" and (row.get("CIG") is not None or row["SKY"] < 13):
            row[name] = None
            continue
        if name not in fields and name in ("CIG","BASE","P01","P06","ASNOW1","ASNOW6","APCP1","APCP6"):
            row[name] = None
            continue
        value = decode(read(path, fields[name]), run, valid)
        if name in ("CIG", "BASE"):
            value = round(value/0.3048) if value is not None and 0 <= value < 25000 else None
        elif name.startswith(("APCP", "ASNOW")):
            # Total water (kg/m²) and snowfall depth (m), both stored in inches.
            if value is not None:
                value = round(value / (25.4 if name.startswith("APCP") else 0.0254), 5)
                if not 0 <= value <= 100:
                    raise ValueError("Invalid accumulation")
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


def timing(day):
    return ("in the morning", "in the afternoon") if day else ("in the evening", "overnight")


def layer(rows):
    # A broken/overcast layer is more representative than stray lower clouds.
    levels = []
    for row in rows:
        height = row.get("CIG")
        if height is None:
            height = row.get("BASE")
        if height is not None and row["SKY"] >= 13:
            levels.append("low" if height < 6500 else "mid-level" if height <= 20000 else "high")
    # Do not infer an intermediate layer by averaging two different heights.
    return next((level for level in levels if levels.count(level) > len(rows)/2), None)


def sky_text(rows, first, second, day):
    def phrase(part):
        cover = sky_label(mean(p["SKY"] for p in part), day)
        level = layer(part)
        if level and cover not in ("sunny", "clear"):
            if cover == "cloudy":
                return f"overcast with {level} clouds"
            if cover == "mostly cloudy":
                return f"mostly cloudy with a {level} layer"
            return f"{cover} with {level} clouds"
        return cover

    if first and second:
        a, b = (mean(p["SKY"] for p in part) for part in (first, second))
        early, late = timing(day)
        if abs(a-b) >= 20 and sky_label(a, day) != sky_label(b, day):
            return f"{phrase(first).capitalize()} {early}, then {phrase(second)} {late}."
        x, y = layer(first), layer(second)
        cover = sky_label(mean(p["SKY"] for p in rows), day).capitalize()
        if x and y and x != y:
            return f"{cover} with {x} clouds {early} and {y} clouds {late}."
        if bool(x) != bool(y):
            return f"{cover} with {x or y} clouds {early if x else late}."
    return phrase(rows).capitalize() + "."


def wind_text(rows, first, second, day):
    def wind(part):
        angle = bearing([r["WDIR"] for r in part if r["WIND"] > 3])
        direction = "Variable" if angle is None else ("N","NE","E","SE","S","SW","W","NW")[int((angle+22.5)/45)%8]
        return direction, int(mean(r["WIND"] for r in part)+0.5)

    def describe(direction, speed):
        if speed <= 3:
            return "Light winds"
        return f"{direction} winds around {speed} mph"

    high = max(r["WIND"] for r in rows)
    gust = max(r["GUST"] for r in rows)
    text = describe(*wind(rows))
    early, late = timing(day)
    gust_time = ""
    if first and second:
        a, before = wind(first)
        b, after = wind(second)
        if a == b and min(before, after) > 3 and abs(after-before) >= 3:
            verb = "increase" if after > before else "ease"
            text = f"{a} winds {verb} from {before} mph {early} to {after} mph {late}"
        elif max(before, after) > 3 and (a != b or abs(after-before) >= 3):
            later = "becoming light" if after <= 3 else f"becoming {b} at {after} mph"
            text = f"{describe(a, before)} {early}, {later} {late}"
        g1, g2 = (max(r["GUST"] for r in part) for part in (first, second))
        if abs(g1-g2) >= 5:
            gust_time = " " + (early if g1 > g2 else late)
    if gust >= max(15, high+5):
        if gust_time and text.endswith(gust_time):
            text += f", gusting to {gust} mph"
        else:
            text += f". Gusts up to {gust} mph{gust_time}"
    return text + "."


def precip_windows(points, left, now):
    # Sum each six-hour interval once. Within a partially elapsed interval
    # use only the remaining one-hour accumulations, including the current hour.
    start = max(left, now.replace(minute=0, second=0, microsecond=0))
    windows = []
    for offset in (6, 12):
        end = left + offset*HOUR
        if start >= end:
            continue
        if start <= end-6*HOUR:
            windows.append((points.get(end, {}), 6))
        else:
            for hour in range(1, int((end-start)/HOUR)+1):
                windows.append((points.get(start+hour*HOUR, {}), 1))
    return windows


def precip_text(points, left, now, day):
    windows = precip_windows(points, left, now)
    halves = [p.get("P06") for p, span in windows if span == 6]
    pop = points[left+12*HOUR].get("P12") if len(halves) == 2 else None
    qualifier = ""
    early, late = timing(day)
    if pop is not None:
        if None not in halves and abs(halves[0]-halves[1]) >= 25:
            qualifier = ", mainly " + (early if halves[0] > halves[1] else late)
    else:
        # Do not add probabilities or claim a full-period chance from a partial window.
        hourly = [p.get("P01") or 0 for p, span in windows if span == 1]
        pop = max((value or 0 for value in halves), default=0)
        if max(hourly, default=0) > pop:
            pop = max(hourly)
            peak = now.replace(minute=0, second=0, microsecond=0) + hourly.index(pop)*HOUR
            qualifier = " around " + peak.astimezone(CENTRAL).strftime("%-I %p")
        elif len(halves) == 1:
            qualifier = " " + late

    def total(field):
        amounts = [p.get(field+str(span)) for p, span in windows]
        return sum(amounts) if amounts and None not in amounts else None

    water, snow = total("APCP"), total("ASNOW")
    chance = int((pop+5)//10)*10
    wet = [p for p, span in windows if (p.get(f"P{span:02}") or 0) >= 5
           or p.get("APCP"+str(span)) or p.get("ASNOW"+str(span))]
    phases = {p.get("phase") for p in wet} - {None}
    if snow:
        phases.add("snow")
    kind = "precipitation"
    if len(phases) == 1:
        kind = next(iter(phases))
    elif phases == {"rain","snow"}:
        kind = "rain or snow"
    # The probability refers to measurable precipitation of any type.
    text = [f"{chance}% chance of {kind}{qualifier}."] if chance else []
    if snow:
        amount = "under 0.1" if snow < 0.05 else f"about {snow:.1f}"
        text.append(f"Snowfall {amount} in.")
    if water:
        # Only assign a water amount to rain if that interval supports rain
        # and has zero snowfall. Do not subtract snow depth from water.
        rain = sum(p["APCP"+str(span)] for p, span in windows
                   if p.get("phase") == "rain" and p.get("ASNOW"+str(span)) == 0)
        if rain:
            text.append(f"Rainfall about {rain:.2f} in." if rain >= 0.005 else "Rainfall under 0.01 in.")
        elif not snow or phases != {"snow"}:
            amount = "under 0.01" if water < 0.005 else f"about {water:.2f}"
            text.append(f"Liquid equivalent {amount} in.")
    return " ".join(text)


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
        parts = [sky_text(rows, first, second, day), wind_text(rows, first, second, day),
                 precip_text(points, left, now, day)]
        periods.append({"name":name, "startTime":iso(left), "endTime":iso(end), "isDaytime":day,
                        "temperature":round(temperature), "detailedForecast":" ".join(filter(None, parts))})
    return {"initializedAt":iso(run), "checkedAt":snapshot["checkedAt"],
            "point":{"name":"Hopkins, MN","latitude":LATITUDE,"longitude":LONGITUDE},
            "stale":now-run > 3*HOUR, "periods":periods}
