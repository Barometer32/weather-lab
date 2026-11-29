"""On-demand U.S. city search and official NWS weather."""
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from io import BytesIO, TextIOWrapper
import json
import math
from pathlib import Path
import re
import time
import unicodedata
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

CENSUS = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2025_Gazetteer/2025_Gaz_"
API = "https://api.weather.gov"
DATA = Path(__file__).with_name("data")
KINDS = {"place": 30_000, "zcta": 30_000}
SUFFIX = re.compile(r" (?:city and borough|city|town|village|borough|municipality|CDP|comunidad|zona urbana)$")


def census_rows(raw):
    with ZipFile(BytesIO(raw)) as archive:
        name, = [name for name in archive.namelist() if name.endswith(".txt")]
        with TextIOWrapper(archive.open(name), encoding="utf-8-sig", errors="replace") as file:
            yield from csv.DictReader(file, delimiter="|")


def install_gazetteers():
    DATA.mkdir(exist_ok=True)
    for kind, minimum in KINDS.items():
        url = f"{CENSUS}{kind}_national.zip"
        for attempt in range(3):
            try:
                with urlopen(url, timeout=25) as response:
                    raw = response.read(5_000_001)
                break
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(attempt + 1)
        if len(raw) > 5_000_000 or sum(1 for _ in census_rows(raw)) < minimum:
            raise ValueError(f"Incomplete Census {kind} gazetteer")
        (DATA / f"{kind}.zip").write_bytes(raw)


def words(value):
    normalized = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(char for char in normalized if not unicodedata.combining(char))
    return " ".join(re.findall(r"[a-z0-9]+", plain))


@lru_cache(maxsize=2)
def gazetteer(kind):
    records = []
    for row in census_rows((DATA / f"{kind}.zip").read_bytes()):
        coords = {"lat": round(float(row["INTPTLAT"]), 4), "lon": round(float(row["INTPTLONG"]), 4)}
        if kind == "zcta":
            records.append((row["GEOID"], {"label": "ZIP " + row["GEOID"], **coords}))
        else:
            name = SUFFIX.sub("", row["NAME"])
            records.append((words(name), {"label": f"{name}, {row['USPS']}", "state": row["USPS"],
                                         "official": row["NAME"], **coords}))
    return dict(records) if kind == "zcta" else records


def search(query):
    query = query.strip()
    if re.fullmatch(r"[0-9]{5}", query):
        hit = gazetteer("zcta").get(query)
        return [hit] if hit else []
    name, comma, state = query.partition(",")
    if not comma:
        parts = query.rsplit(maxsplit=1)
        if len(parts) == 2 and re.fullmatch(r"[A-Za-z]{2}", parts[1]):
            name, state = parts
    name, state = words(name), state.strip().upper()
    if len(name) < 2:
        return []
    matches = [(key, place) for key, place in gazetteer("place")
               if key.startswith(name) and (not state or state == place["state"])]
    exact = [(key, place) for key, place in matches if key == name]
    matches = exact or matches
    counts = {}
    for _, place in matches:
        counts[place["label"]] = counts.get(place["label"], 0) + 1
    matches.sort(key=lambda entry: (len(entry[0]), entry[1]["label"], entry[1]["lat"], entry[1]["lon"]))
    return [{"label": place["label"] if counts[place["label"]] == 1 else f"{place['official']}, {place['state']}",
             "lat": place["lat"], "lon": place["lon"]} for _, place in matches[:12]]


class NoCoverage(ValueError):
    pass


def read(path):
    request = Request(API + path, headers={"Accept": "application/geo+json",
                                          "User-Agent": "Weather-Lab (https://github.com/Barometer32/weather-lab)"})
    with urlopen(request, timeout=6) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("NWS response exceeds expected size")
    return json.loads(raw)


def optional(path):
    try:
        return read(path)
    except (OSError, ValueError):
        return None


@lru_cache(maxsize=128)
def point_details(point, day):
    try:
        props = read("/points/" + point)["properties"]
    except HTTPError as error:
        if error.code == 404:
            raise NoCoverage("The NWS point forecast is unavailable at this location.") from error
        raise
    office, x, y = props["gridId"], props["gridX"], props["gridY"]
    if not re.fullmatch(r"[A-Z]{3}", office) or not isinstance(x, int) or not isinstance(y, int):
        raise ValueError("Unexpected NWS grid")
    return props, f"/gridpoints/{office}/{x},{y}"


def quantity(props, key, units):
    entry = props.get(key) or {}
    value = entry.get("value")
    unit = str(entry.get("unitCode", "")).split(":")[-1]
    if isinstance(value, (float, int)) and math.isfinite(value) and unit in units:
        return units[unit](value)
    return None


def observation(stations):
    if not stations:
        return None
    to_f = {"degC": lambda v: round(v * 1.8 + 32), "degF": round}
    to_mph = {"km_h-1": lambda v: round(v / 1.609344), "m_s-1": lambda v: round(v * 2.23694),
              "kn": lambda v: round(v * 1.15078), "mi_h-1": round}
    stale = None
    for feature in stations.get("features", [])[:4]:
        station = feature["properties"]
        code = station.get("stationIdentifier", "")
        if not re.fullmatch(r"[A-Z0-9]{3,8}", code):
            continue
        payload = optional(f"/stations/{code}/observations/latest")
        props = payload.get("properties", {}) if payload else {}
        temp = quantity(props, "temperature", to_f)
        try:
            stamp = datetime.fromisoformat(props.get("timestamp", ""))
            if stamp.tzinfo is None:
                continue
        except (TypeError, ValueError):
            continue
        if temp is None:
            continue
        to_inhg = {"Pa": lambda v: round(v / 3386.389, 2)}
        pressure = quantity(props, "seaLevelPressure", to_inhg)
        if pressure is None:
            pressure = quantity(props, "barometricPressure", to_inhg)
        item = {"station": code, "name": station.get("name"), "time": stamp.isoformat(),
                "conditions": props.get("textDescription"), "temperature": temp,
                "dewpoint": quantity(props, "dewpoint", to_f),
                "heatIndex": quantity(props, "heatIndex", to_f),
                "windChill": quantity(props, "windChill", to_f),
                "windSpeed": quantity(props, "windSpeed", to_mph),
                "gust": quantity(props, "windGust", to_mph),
                "windDirection": quantity(props, "windDirection", {"degree_(angle)": round}),
                "humidity": quantity(props, "relativeHumidity", {"percent": round}),
                "pressure": pressure,
                "visibility": quantity(props, "visibility", {"m": lambda v: round(v / 1609.344, 1)})}
        if datetime.now(timezone.utc) - stamp <= timedelta(hours=3):
            return item
        if stale is None or stamp > datetime.fromisoformat(stale["time"]):
            stale = item
    return stale


def periods(payload, limit):
    if not payload:
        return None
    props = payload.get("properties", {})
    fields = ("name", "startTime", "temperature", "temperatureUnit", "isDaytime",
              "windSpeed", "windDirection", "shortForecast", "detailedForecast")
    return {"updated": props.get("updateTime") or props.get("updated"),
            "periods": [{**{key: item.get(key) for key in fields},
                         "precip": (item.get("probabilityOfPrecipitation") or {}).get("value")}
                        for item in props.get("periods", [])[:limit]]}


@lru_cache(maxsize=64)
def cached_weather(point, slot):
    meta, grid = point_details(point, slot // 288)

    def current():
        return observation(optional(grid + "/stations"))

    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(optional, path) for path in
                (grid + "/forecast", grid + "/forecast/hourly", "/alerts/active?point=" + point)]
        latest = pool.submit(current)
        forecast, hourly, alerts = (job.result() for job in jobs)
    observed = latest.result()
    if not any((forecast, hourly, alerts, observed)):
        raise OSError("NWS data unavailable")
    zone = meta.get("timeZone") or "UTC"
    radar = meta.get("radarStation") or ""
    lat, lon = point.split(",")
    return {"timeZone": zone, "observation": observed, "forecast": periods(forecast, 14), "hourly": periods(hourly, 24),
            "alerts": [{key: item.get("properties", {}).get(key)
                        for key in ("event", "headline", "description", "instruction")}
                       for item in alerts.get("features", [])] if alerts is not None else None,
            "links": {"forecast": f"https://forecast.weather.gov/MapClick.php?lat={lat}&lon={lon}",
                      "radar": f"https://radar.weather.gov/station/{radar}/standard" if re.fullmatch(r"[A-Z0-9]{4}", radar) else None,
                      "history": f"https://www.weather.gov/wrh/timeseries?site={observed['station']}" if observed else None}}


def weather(lat, lon):
    point = f"{lat:.4f},{lon:.4f}"
    return cached_weather(point, int(time.monotonic() // 300))


if __name__ == "__main__":
    install_gazetteers()
