"""Prepare NOAA NBM CONUS GRIB2 forecasts for the Hopkins point."""
from datetime import datetime, timedelta
from math import isfinite
from statistics import mean
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from nws_forecast import LATITUDE, LONGITUDE

HOUR = timedelta(hours=1)
HOURLY = "nbm-grid-hourly"
OUTLOOK = "nbm-grid-outlook"
STAGING = "live/nbm-grid-progress.json"
NOMADS = "https://nomads.ncep.noaa.gov/cgi-bin/filter_blend.pl"
ARCHIVE = "https://noaa-nbm-grib2-pds.s3.amazonaws.com"
HOURLY_LEADS = tuple(range(1, 30))
OUTLOOK_LEADS = tuple(range(6, 181, 6))
FIELDS = {
    (0, 0, 103, 2): "temp",
    (0, 6, 103, 2): "dew",
    (2, 0, 103, 10): "direction",
    (2, 1, 103, 10): "speed",
    (2, 22, 103, 10): "gust",
    (4, 7, 1, 0): "solar",
    (6, 1, 1, 0): "sky",
    (6, 1, 195, 0): "layer1",
    (6, 1, 196, 0): "layer2",
    (6, 1, 197, 0): "layer3",
    (6, 13, 2, 0): "base",
    (6, 13, 215, 0): "ceiling",
}
HOURLY_VARS = ("TMP", "DPT", "WDIR", "WIND", "GUST", "DSWRF", "TCDC", "CEIL", "APCP")
OUTLOOK_VARS = ("TMP", "TMAX", "TMIN", "WDIR", "WIND", "GUST", "TCDC", "APCP")


def iso(value):
    return value.isoformat().replace("+00:00", "Z")


def hour_floor(value):
    return value.replace(minute=0, second=0, microsecond=0)


def source_path(cycle, lead):
    folder = f"/blend.{cycle:%Y%m%d}/{cycle:%H}/core"
    return folder, f"blend.t{cycle:%H}z.core.f{lead:03}.co.grib2"


def available(cycle, lead):
    folder, name = source_path(cycle, lead)
    request = Request(f"{ARCHIVE}{folder}/{name}.idx", method="HEAD")
    try:
        with urlopen(request, timeout=8) as response:
            # Some intermediate cycles publish an APCP-only extended file.
            return int(response.headers.get("Content-Length", "0")) > 1000
    except HTTPError as error:
        if error.code == 404:
            return False
        raise


def grib_url(cycle, lead, kind):
    folder, name = source_path(cycle, lead)
    variables = HOURLY_VARS if kind == HOURLY else OUTLOOK_VARS
    query = {"dir": folder, "file": name, "subregion": "", "all_lev": "on",
             "leftlon": f"{LONGITUDE - .07:.4f}", "rightlon": f"{LONGITUDE + .07:.4f}",
             "bottomlat": f"{LATITUDE - .06:.4f}", "toplat": f"{LATITUDE + .06:.4f}"}
    query.update({f"var_{field}": "on" for field in variables})
    return f"{NOMADS}?{urlencode(query)}"


def grib_messages(raw):
    offset = 0
    while offset < len(raw):
        size = int.from_bytes(raw[offset + 8:offset + 16], "big")
        end = offset + size
        if size < 20 or end > len(raw) or raw[offset:offset + 4] != b"GRIB" or raw[end - 4:end] != b"7777":
            raise ValueError("NOAA did not return a complete GRIB2 subset")
        yield raw[offset:end]
        offset = end


def decode_grid(raw, cycle, lead):
    from eccodes import (codes_get_double, codes_get_long, codes_grib_find_nearest,
                          codes_new_from_message, codes_release)

    result = {}
    expected_date = int(cycle.strftime("%Y%m%d"))
    expected_time = cycle.hour * 100
    for encoded in grib_messages(raw):
        message = codes_new_from_message(encoded)
        try:
            def get(key):
                return codes_get_long(message, key)

            if get("edition") != 2 or get("dataDate") != expected_date or get("dataTime") != expected_time:
                raise ValueError("Unexpected NBM cycle")
            if get("discipline") != 0 or get("endStep") != lead:
                continue
            category, number = get("parameterCategory"), get("parameterNumber")
            surface, level = get("typeOfFirstFixedSurface"), get("scaledValueOfFirstFixedSurface")
            template = get("productDefinitionTemplateNumber")
            field = None
            if template == 0:
                field = FIELDS.get((category, number, surface, level))
            elif template == 8 and (category, surface, level) == (0, 103, 2):
                if lead - get("startStep") == 12:
                    field = {4: "high", 5: "low"}.get(number)
            elif (category, number, surface) == (1, 8, 1):
                span = lead - get("startStep")
                if template == 8 and span == 1:
                    field = "precip"
                elif template == 9 and span in (1, 6, 12) and get("probabilityType") == 1:
                    limit = get("scaledValueOfUpperLimit") / 10 ** get("scaleFactorOfUpperLimit")
                    if abs(limit - .254) < .0001:
                        field = f"pop{span}"
            if field is None:
                continue
            nearest = codes_grib_find_nearest(message, LATITUDE, LONGITUDE)[0]
            value = nearest["value"]
            if field in ("base", "ceiling") and not 0 <= value <= 20_000:
                continue
            if isfinite(value) and value != codes_get_double(message, "missingValue"):
                result[field] = value
            result["grid"] = [round(nearest["lat"], 4), round((nearest["lon"] + 180) % 360 - 180, 4)]
        finally:
            codes_release(message)
    return result


def fetch_grid(cycle, lead, kind):
    request = Request(grib_url(cycle, lead, kind),
                      headers={"User-Agent": "Weather-Lab (https://github.com/Barometer32/weather-lab)"})
    with urlopen(request, timeout=15) as response:
        raw = response.read(300_001)
    if len(raw) > 300_000:
        raise ValueError("Unexpectedly large NBM point subset")
    values = decode_grid(raw, cycle, lead)
    required = ("grid", "temp", "sky", "speed", "direction")
    if kind == HOURLY:
        required += ("dew", "pop1", "precip")
    if any(key not in values for key in required):
        raise ValueError(f"Incomplete NBM GRIB2 fields at lead {lead}")
    return values


def ready_cycle(kind, now, previous):
    cycle = hour_floor(now)
    if kind == HOURLY:
        if now.minute < 25:
            cycle -= HOUR
        intervals = range(4)
        step = HOUR
        lead = HOURLY_LEADS[-1]
    else:
        cycle = cycle.replace(hour=cycle.hour // 6 * 6)
        intervals = range(2)
        step = 6 * HOUR
        lead = OUTLOOK_LEADS[-1]
    for offset in intervals:
        candidate = cycle - offset * step
        if iso(candidate) <= (previous or {}).get("cycle", ""):
            break
        if available(candidate, lead):
            return candidate
    return None


def collect(store, now, *, fetch=fetch_grid, clock=monotonic, wait=sleep):
    """Fetch bounded batches of point subsets, then publish each finished cycle."""
    progress = store.read_json(STAGING) or {}
    # Give the hourly table priority, while preserving partial outlook work.
    for kind, leads in ((HOURLY, HOURLY_LEADS), (OUTLOOK, OUTLOOK_LEADS)):
        key = f"live/{kind}.json"
        previous = store.read_json(key)
        pending = progress.get(kind)
        if pending and (previous or {}).get("cycle", "") >= pending["cycle"]:
            pending = None
        if pending and now - datetime.fromisoformat(pending["cycle"]) > 12 * HOUR:
            pending = None
        if pending is None:
            cycle = ready_cycle(kind, now, previous)
            if cycle is None:
                continue
            pending = {"cycle": iso(cycle), "points": []}
        else:
            cycle = datetime.fromisoformat(pending["cycle"])
        progress[kind] = pending
        points = pending["points"]
        started = clock()
        try:
            for lead in leads[len(points):len(points) + 4]:
                if clock() - started > 40:
                    break
                points.append(fetch(cycle, lead, kind))
                if len(points) == len(leads):
                    break
                # NOAA asks for at least ten seconds between filter fetches.
                if clock() - started <= 30:
                    wait(10)
                else:
                    break
        finally:
            store.write_json(STAGING, progress)
        if len(points) == len(leads):
            newest = store.read_json(key)
            if not newest or newest["cycle"] < pending["cycle"]:
                store.write_json(key, {**pending, "checkedAt": iso(now)})
            progress.pop(kind)
            store.write_json(STAGING, progress)
        return {"product": kind, "cycle": pending["cycle"], "fieldsReady": len(points),
                "totalHours": len(leads)}
    return {"status": "waiting for the next NBM run"}


def fahrenheit(value):
    return (value - 273.15) * 1.8 + 32


def condition(point):
    def unit(key, scale=1):
        value = point.get(key)
        return round(value * scale) if value is not None else None

    return {
        "temp": round(fahrenheit(point["temp"])),
        "dew": round(fahrenheit(point["dew"])) if "dew" in point else None,
        "direction": unit("direction"), "speed": unit("speed", 2.236936),
        "gust": unit("gust", 2.236936), "sky": unit("sky"), "solar": unit("solar"),
        "base": unit("base", 3.28084), "ceiling": unit("ceiling", 3.28084),
        "layers": [unit(field) for field in ("layer1", "layer2", "layer3")],
    }


def hourly_rows(data, now, observation_hour=None):
    cycle = datetime.fromisoformat(data["cycle"])
    scheduled_hour = hour_floor(now)
    start = max(scheduled_hour, (observation_hour or scheduled_hour) + HOUR)
    rows = []
    for lead, point, following in zip(HOURLY_LEADS, data["points"], data["points"][1:]):
        valid = cycle + lead * HOUR
        if valid < start:
            continue
        rows.append({"time": iso(valid), "endTime": iso(valid + HOUR), **condition(point),
                     "precip": round(following["pop1"]), "amount": round(following["precip"] / 25.4, 4)})
    return rows[:24]


def sky_phrase(percent):
    if percent <= 20:
        return "Clear"
    if percent < 40:
        return "Mostly clear"
    if percent < 60:
        return "Partly cloudy"
    if percent < 80:
        return "Mostly cloudy"
    return "Cloudy"


def outlook_rows(data, now):
    cycle = datetime.fromisoformat(data["cycle"])
    timeline = {cycle + lead * HOUR: point for lead, point in zip(OUTLOOK_LEADS, data["points"])}
    first = now.replace(hour=12 if now.hour >= 12 else 0, minute=0, second=0, microsecond=0)
    rows = []
    for index in range(14):
        start = first + index * 12 * HOUR
        end = start + 12 * HOUR
        periods = [point for time, point in timeline.items() if max(start, now) <= time <= end]
        if not periods:
            continue
        cloudy = round(mean(point["sky"] for point in periods))
        temps = [fahrenheit(point["temp"]) for point in periods]
        daytime = start.hour == 12
        extreme_field = "high" if daytime else "low"
        official = timeline.get(end, {}).get(extreme_field) if index > 0 else None
        extreme = (round(fahrenheit(official)) if official is not None
                   else round((max if daytime else min)(temps)))
        wind = condition(periods[len(periods) // 2])
        wind_gust = max(round(point.get("gust", 0) * 2.236936) for point in periods)
        directions = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
        direction = directions[round(wind["direction"] / 45) % 8]
        wind_text = (f"{direction} wind around {wind['speed']} mph" if wind["speed"] > 3
                     else "Light wind")
        if wind_gust >= wind["speed"] + 5:
            wind_text += f", gusting to {wind_gust} mph"
        chance = (timeline.get(end, {}).get("pop12") if index > 0 else None)
        precip = ""
        if chance is not None:
            precip = f" {round(chance)}% chance of precipitation."
        else:
            chances = [point["pop6"] for point in periods if "pop6" in point]
            if chances:
                precip = f" Six-hour precipitation chances up to {round(max(chances))}%."
        limit = "High" if daytime else "Low"
        rows.append({"start": iso(start), "end": iso(end), "isDay": daytime,
                     "text": f"{sky_phrase(cloudy)} ({cloudy}% sky cover). {limit} near {extreme}°F. {wind_text}.{precip}"})
    return rows
