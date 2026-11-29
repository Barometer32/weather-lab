"""Three-airport NBM guidance from NOAA station bulletins."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from math import floor
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

STATIONS = ("KMSP", "KFCM", "KMIC")
KINDS = ("NBH", "NBE")
BUCKET = "https://noaa-nbm-grib2-pds.s3.amazonaws.com/"
SNAPSHOT = "nbm"
KEY = f"live/{SNAPSHOT}.json"
VERSION = "nbm-station-blend-v1"
ONE_HOUR = timedelta(hours=1)
HEADER = re.compile(rb"^\s*(KMSP|KFCM|KMIC)\s+NBM\s+(NBH|NBE) GUIDANCE\s+(\d\d/\d\d/\d{4})\s+(\d{4}) UTC")
WINDOW = 192 * 1024


def iso(value):
    return value.isoformat().replace("+00:00", "Z")


def open_source(path, headers=None):
    return urlopen(Request(BUCKET + path, headers=headers or {}), timeout=12)


def file_prefix(cycle):
    return f"blend.{cycle:%Y%m%d}/{cycle:%H}/text/"


def file_key(cycle, kind):
    return f"{file_prefix(cycle)}blend_{kind.lower()}tx.t{cycle:%H}z"


def available(cycle):
    query = urlencode({"list-type": 2, "prefix": file_prefix(cycle)})
    with open_source("?" + query) as response:
        keys = {item.text for item in ET.fromstring(response.read(32_001)).iterfind(".//{*}Key")}
    return all(file_key(cycle, kind) in keys for kind in KINDS)


def cards(lines, cycle, kind, offset=0):
    """Extract whole station cards and their byte positions for the next poll."""
    result, positions = {}, {}
    station = None
    for line in lines:
        position = offset
        offset += len(line)
        if station is not None:
            if line.strip():
                body.append(line.decode("ascii", errors="replace").rstrip("\r\n"))
                continue
            result[station], positions[station] = body, header_at
            station = None
            if all(code in result for code in STATIONS):
                break
        if line.lstrip()[:4] not in (b"KMSP", b"KFCM", b"KMIC"):
            continue
        matched = HEADER.match(line)
        if not matched or matched[2].decode() != kind:
            continue
        issued = datetime.strptime((matched[3] + b" " + matched[4]).decode(), "%m/%d/%Y %H%M")
        if issued.replace(tzinfo=timezone.utc) != cycle:
            continue
        station = matched[1].decode()
        body, header_at = [], position
    return result, positions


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
            cells = [line[i:i+3] for i in range(5, len(line), 3)]
        else:
            cells = [piece[i:i+4] for piece in line[6:].split("|") for i in (0, 4)]
        table[field] = [value(cell) for cell in cells]
    if kind == "NBH":
        valid_times = [cycle + ONE_HOUR * (i + 1) for i in range(25)]
        if table.get("UTC", [])[:25] != [moment.hour for moment in valid_times]:
            raise ValueError("Unexpected NBH valid-hour sequence")
    else:
        valid_times = [cycle + ONE_HOUR * lead if lead is not None and 0 < lead <= 192 else None
                       for lead in table.get("FHR", [])]
    rows = {valid: {key: cells[i] if i < len(cells) else None
                    for key, cells in table.items()} for i, valid in enumerate(valid_times) if valid}
    required = "TMP" if kind == "NBH" else "TXN"
    if len(rows) < (25 if kind == "NBH" else 14) or any(row.get(required) is None for row in rows.values()):
        raise ValueError(f"Incomplete {kind} station bulletin")
    return rows


def fetch_bulletin(cycle, kind, hints):
    path = file_key(cycle, kind)
    if all(isinstance(hints.get(code), int) for code in STATIONS):
        found, offsets = {}, {}
        for code in STATIONS:
            start = max(0, hints[code] - WINDOW)
            end = hints[code] + WINDOW
            with open_source(path, {"Range": f"bytes={start}-{end}"}) as response:
                if response.status != 206:
                    break
                parts, positions = cards(response, cycle, kind, start)
            found.update(parts)
            offsets.update(positions)
        if all(code in found for code in STATIONS):
            try:
                return {code: parse_card(found[code], cycle, kind) for code in STATIONS}, offsets
            except ValueError:
                pass  # A range can end in the middle of a card.
    with open_source(path) as response:
        found, offsets = cards(response, cycle, kind)
    if not all(code in found for code in STATIONS):
        raise ValueError(f"{kind} bulletin is missing a Twin Cities station")
    return {code: parse_card(found[code], cycle, kind) for code in STATIONS}, offsets


def rounded(values):
    return floor(sum(values) / len(values) + .5) if values else None


def blend(rows, kind):
    from app import wind_mean

    def average(field, *, minimum=0, maximum=100, scale=1, all_sites=True):
        values = [row.get(field) for row in rows]
        usable = [number * scale for number in values if number is not None and minimum <= number <= maximum]
        return rounded(usable) if len(usable) == 3 or not all_sites else None

    wind = wind_mean([{"wspd": row.get("WSP"),
                       "wdir": row["WDR"] * 10 if row.get("WDR") is not None and 1 <= row["WDR"] <= 36 else None}
                      for row in rows], speed_digits=6)
    speed = wind["speedMph"]
    gust = average("GST", maximum=200, scale=1.150779)
    data = {"temp": average("TMP", minimum=-95, maximum=160), "sky": average("SKY"),
            "speed": floor(speed + .5) if speed is not None else None,
            "direction": wind["direction"], "gust": gust}
    if kind == "NBE":
        return {**data, "extreme": average("TXN", minimum=-95, maximum=160), "precip": average("P12")}
    return {**data, "dew": average("DPT", minimum=-95, maximum=120), "precip": average("P01"),
            "solar": average("SOL", maximum=200, scale=10),
            "base": average("LCB", maximum=700, scale=100, all_sites=False),
            "ceiling": average("CIG", maximum=700, scale=100, all_sites=False),
            "noCeiling": all(row.get("CIG") in (-88, 888) for row in rows)}


def blend_bulletin(stations, kind):
    valid = sorted(set.intersection(*(set(stations[code]) for code in STATIONS)))
    return {iso(moment): blend([stations[code][moment] for code in STATIONS], kind) for moment in valid}


def collect(store, now):
    previous = store.read_json(KEY) or {}
    if previous.get("version") != VERSION:
        previous = {}
    cycle = (now - timedelta(minutes=25)).replace(minute=0, second=0, microsecond=0)
    for offset in range(4):
        candidate = cycle - ONE_HOUR * offset
        if iso(candidate) <= previous.get("cycle", ""):
            break
        if not available(candidate):
            continue
        hints = previous.get("offsets", {})
        with ThreadPoolExecutor(max_workers=2) as pool:
            hourly, extended = list(pool.map(lambda kind: fetch_bulletin(candidate, kind, hints.get(kind, {})), KINDS))
        hours = blend_bulletin(hourly[0], "NBH")
        daily = blend_bulletin(extended[0], "NBE")
        if len(hours) != 25 or len(daily) < 14:
            raise ValueError("The three station bulletins do not share a complete forecast window")
        for stamp, row in hours.items():
            ending = iso(datetime.fromisoformat(stamp) + ONE_HOUR)
            row["precip"] = hours[ending]["precip"] if ending in hours else None
        # When the new run starts at lead 1, retain the previous run's forecast
        # for the current hour so the view can begin there after the switchover.
        old = {stamp: row for stamp, row in previous.get("hours", {}).items()
               if iso(candidate) <= stamp < min(hours)}
        result = {"version": VERSION, "checkedAt": iso(now), "cycle": iso(candidate),
                  "hours": {**old, **hours}, "extended": daily, "previousHourCycle": previous.get("cycle") if old else None,
                  "offsets": {"NBH": hourly[1], "NBE": extended[1]}}
        latest = store.read_json(KEY) or {}
        if latest.get("cycle", "") > result["cycle"]:
            return {"cycle": latest["cycle"], "status": "newer run already published"}
        store.write_json(KEY, result)
        return {"cycle": result["cycle"]}
    return {"cycle": previous.get("cycle"), "status": "waiting for both station bulletins"}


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
    for index in range(14):
        begin = start + half_day * index
        end = begin + half_day
        is_day = end.hour == 0
        rows = [row for stamp, row in hourly.items() if iso(max(begin, now)) <= stamp < iso(end)]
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
        if speed is not None:
            when = " near period end" if guidance else ""
            gust_text = f", gusting to {gust} mph" if gust is not None and gust >= speed + 5 else ""
            wind = f"{heading}wind{when} around {floor(speed + .5)} mph{gust_text}."
            wind = wind[0].upper() + wind[1:]
        periods.append({"start": iso(max(begin, now)), "end": iso(end), "isDay": is_day, "partial": index == 0,
                        "source": "NBH" if near_term else "NBE",
                        "text": " ".join(part for part in (temperature, sky_text, precip_text, wind) if part)})
    return periods


def view(data, now):
    start = now.replace(minute=0, second=0, microsecond=0)
    hours = data["hours"]
    future = [(stamp, row) for stamp, row in sorted(hours.items()) if stamp >= iso(start)][:24]
    return {"version": VERSION, "cycle": data["cycle"], "checkedAt": data["checkedAt"],
            "stale": data.get("stale", False), "stations": STATIONS,
            "hourly": [{"time": stamp, "cycle": data.get("previousHourCycle") if stamp <= data["cycle"] else data["cycle"], **row}
                       for stamp, row in future],
            "outlook": narrative(hours, data["extended"], now)}
