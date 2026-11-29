"""Operational NBH and NBE text guidance for Flying Cloud Airport."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from math import floor
import re
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree

STATION = "KFCM"
KINDS = ("NBH", "NBE")
BUCKET = "https://noaa-nbm-grib2-pds.s3.amazonaws.com/"
SNAPSHOT = "nbm-text"
KEY = f"live/{SNAPSHOT}.json"
ONE_HOUR = timedelta(hours=1)
HEADER = re.compile(rb"^\s*KFCM\s+NBM\s+(?:V[\d.]+\s+)?(NBH|NBE) GUIDANCE\s+(\d\d/\d\d/\d{4})\s+(\d{4}) UTC")
WINDOW = 128 * 1024


def iso(value):
    return value.isoformat().replace("+00:00", "Z")


def file_prefix(cycle):
    return f"blend.{cycle:%Y%m%d}/{cycle:%H}/text/"


def file_key(cycle, kind):
    return f"{file_prefix(cycle)}blend_{kind.lower()}tx.t{cycle:%H}z"


def open_source(path, headers=None):
    return urlopen(Request(BUCKET + path, headers=headers or {}), timeout=15)


def available(cycle):
    query = urlencode({"list-type": 2, "prefix": file_prefix(cycle)})
    with open_source("?" + query) as response:
        keys = {item.text for item in ElementTree.fromstring(response.read(32_001)).iterfind(".//{*}Key")}
    return all(file_key(cycle, kind) in keys for kind in KINDS)


def read_card(lines, cycle, kind, offset=0):
    """Extract a complete station card and its offset for the next run."""
    body = None
    for line in lines:
        position = offset
        offset += len(line)
        if body is not None:
            if not line.strip():
                return body, header_at
            body.append(line.decode("ascii").rstrip("\r\n"))
            continue
        if line.lstrip()[:4] != STATION.encode():
            continue
        header = HEADER.match(line)
        if not header or header[1].decode() != kind:
            continue
        published = datetime.strptime((header[2] + b" " + header[3]).decode(), "%m/%d/%Y %H%M")
        if published.replace(tzinfo=timezone.utc) == cycle:
            body, header_at = [], position
    raise ValueError(f"Complete {kind} card for {STATION} unavailable")


def value(cell):
    try:
        number = int(cell)
    except ValueError:
        return None
    return number if number not in (-99, 999) else None


def parse_card(lines, cycle, kind):
    table = {}
    for line in lines:
        field = line[:4].strip()
        if not field:
            continue
        if kind == "NBH":
            cells = [line[i:i + 3] for i in range(5, len(line), 3)]
        else:
            cells = [piece[i:i + 4] for piece in line[6:].split("|") for i in (0, 4)]
        table[field] = [value(cell) for cell in cells]
    if kind == "NBH":
        hours = [cycle + ONE_HOUR * lead for lead in range(1, 26)]
        if table.get("UTC", [])[:25] != [hour.hour for hour in hours]:
            raise ValueError("Unexpected NBH valid-hour sequence")
    else:
        hours = [cycle + ONE_HOUR * lead if lead is not None and 0 < lead <= 192 else None
                 for lead in table.get("FHR", [])]
    rows = {iso(hour): {key: cells[i] if i < len(cells) else None
                        for key, cells in table.items()} for i, hour in enumerate(hours) if hour}
    required = "TMP" if kind == "NBH" else "TXN"
    if len(rows) < (25 if kind == "NBH" else 14) or any(row.get(required) is None for row in rows.values()):
        raise ValueError(f"Incomplete {kind} guidance")
    return rows


def fetch_bulletin(cycle, kind, hint):
    path = file_key(cycle, kind)
    if isinstance(hint, int):
        start = max(0, hint - WINDOW)
        try:
            with open_source(path, {"Range": f"bytes={start}-{hint + WINDOW}"}) as response:
                if response.status == 206:
                    body, offset = read_card(response, cycle, kind, start)
                    return parse_card(body, cycle, kind), offset
        except ValueError:
            pass  # NOAA can reorder stations between cycles.
        except HTTPError as error:
            if error.code != 416:
                raise
    with open_source(path) as response:
        body, offset = read_card(response, cycle, kind)
    return parse_card(body, cycle, kind), offset


def rounded(values):
    return floor(sum(values) / len(values) + .5) if values else None


def bounded(row, field, low, high):
    item = row.get(field)
    return item if item is not None and low <= item <= high else None


def scaled(row, field, low, high, factor):
    item = bounded(row, field, low, high)
    return item * factor if item is not None else None


def conditions(row, kind):
    data = {"temp": bounded(row, "TMP", -95, 160), "sky": bounded(row, "SKY", 0, 100),
            "speed": scaled(row, "WSP", 0, 200, 1.150779),
            "direction": scaled(row, "WDR", 1, 36, 10),
            "gust": scaled(row, "GST", 0, 200, 1.150779)}
    for field in ("speed", "gust"):
        if data[field] is not None:
            data[field] = floor(data[field] + .5)
    if kind == "NBE":
        return {**data, "extreme": bounded(row, "TXN", -95, 160), "precip": bounded(row, "P12", 0, 100)}
    return {**data, "dew": bounded(row, "DPT", -95, 120), "precip": bounded(row, "P01", 0, 100),
            "amount": scaled(row, "Q01", 0, 998, .01), "solar": scaled(row, "SOL", 0, 200, 10),
            "base": scaled(row, "LCB", 0, 700, 100), "ceiling": scaled(row, "CIG", 0, 700, 100),
            "noCeiling": row.get("CIG") == -88}


def forward_hours(rows):
    """P01 and Q01 are valid for the one-hour interval ending at their label."""
    results = {}
    for stamp, row in rows.items():
        end = iso(datetime.fromisoformat(stamp) + ONE_HOUR)
        following = rows.get(end, {})
        results[stamp] = {**row, "time": stamp, "endTime": end,
                          "precip": following.get("precip"), "amount": following.get("amount")}
    return results


def collect(store, now):
    previous = store.read_json(KEY) or {}
    cycle = (now - timedelta(minutes=25)).replace(minute=0, second=0, microsecond=0)
    for offset in range(4):
        candidate = cycle - ONE_HOUR * offset
        if iso(candidate) <= previous.get("cycle", ""):
            break
        if not available(candidate):
            continue
        hints = previous.get("offsets", {})
        with ThreadPoolExecutor(max_workers=2) as pool:
            hourly, extended = pool.map(lambda kind: fetch_bulletin(candidate, kind, hints.get(kind)), KINDS)
        hours = forward_hours({stamp: conditions(row, "NBH") for stamp, row in hourly[0].items()})
        # Preserve the overlapping current-hour forecast when CURRENT is still
        # awaiting the latest observation and the new bulletin starts at lead 1.
        preceding = {stamp: row for stamp, row in previous.get("hours", {}).items()
                     if iso(candidate) <= stamp < min(hours)}
        result = {"station": STATION, "checkedAt": iso(now), "cycle": iso(candidate),
                  "hours": {**preceding, **hours},
                  "extended": {stamp: conditions(row, "NBE") for stamp, row in extended[0].items()},
                  "offsets": {"NBH": hourly[1], "NBE": extended[1]}}
        latest = store.read_json(KEY) or {}
        if latest.get("cycle", "") <= result["cycle"]:
            store.write_json(KEY, result)
        return {"cycle": max(latest.get("cycle", ""), result["cycle"]), "station": STATION}
    return {"cycle": previous.get("cycle"), "status": "waiting for a newer station bulletin"}


def hourly_rows(data, now, observation_hour=None):
    clock_hour = now.replace(minute=0, second=0, microsecond=0)
    start = iso(max(clock_hour, (observation_hour or clock_hour) + ONE_HOUR))
    return [row for stamp, row in sorted(data["hours"].items()) if stamp >= start][:24]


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


def narrative(hourly, extended, now):
    from app import wind_mean

    periods = []
    start = now.replace(hour=12 if now.hour >= 12 else 0, minute=0, second=0, microsecond=0)
    half_day = timedelta(hours=12)
    for index in range(15):
        begin = start + half_day * index
        end = begin + half_day
        is_day = end.hour == 0
        rows = [row for stamp, row in hourly.items() if stamp < iso(end) and row["endTime"] > iso(max(begin, now))]
        guidance = extended.get(iso(end))
        near_term = not guidance and bool(rows)
        if guidance:
            temp, sky, precip = (guidance.get(key) for key in ("extreme", "sky", "precip"))
            sky_text = f"{sky}% sky cover near the end of the period." if sky is not None else ""
            precip_text = f"{precip}% chance of precipitation in the 12-hour period." if precip is not None else ""
            speed, direction, gust = (guidance.get(key) for key in ("speed", "direction", "gust"))
        elif rows:
            temps = [row["temp"] for row in rows if row["temp"] is not None]
            temp = (max if is_day else min)(temps) if temps else None
            sky = rounded([row["sky"] for row in rows if row["sky"] is not None])
            chances = [row["precip"] for row in rows if row["precip"] is not None]
            sky_text = f"{sky_phrase(sky)} ({sky}% average sky cover)." if sky is not None else ""
            precip_text = f"Hourly precipitation chances up to {max(chances)}%." if chances else ""
            winds = wind_mean([{"wspd": row["speed"] / 1.150779 if row["speed"] is not None else None,
                                "wdir": row["direction"]} for row in rows])
            speed, direction = winds["speedMph"], winds["direction"]
            gust = max((row["gust"] for row in rows if row["gust"] is not None), default=None)
        else:
            continue
        temperature = f"{'High' if is_day else 'Low'} near {temp}°F." if temp is not None else ""
        headings = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
        heading = headings[floor(direction / 45 + .5) % 8] + " " if direction is not None else ""
        wind = ""
        if speed is not None and speed <= 3:
            wind = "Light wind."
        elif speed is not None:
            when = " near period end" if guidance else ""
            gust_text = f", gusting to {gust} mph" if gust is not None and gust >= speed + 5 else ""
            wind = f"{heading}wind{when} around {floor(speed + .5)} mph{gust_text}."
            wind = wind[0].upper() + wind[1:]
        periods.append({"start": iso(max(begin, now)), "end": iso(end), "isDay": is_day, "partial": index == 0,
                        "source": "NBH" if near_term else "NBE",
                        "text": " ".join(part for part in (temperature, sky_text, precip_text, wind) if part)})
        if len(periods) == 14:
            break
    return periods
