"""Operational NBM text guidance blended across three Twin Cities airports."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import logging
from math import floor
import re
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree

STATIONS = ("KFCM", "KMIC", "KMSP")
KINDS = ("NBH", "NBE")
BUCKET = "https://noaa-nbm-grib2-pds.s3.amazonaws.com/"
SNAPSHOT = "nbm-text-blend-v1"
KEY = f"live/{SNAPSHOT}.json"
ONE_HOUR = timedelta(hours=1)
HEADER = re.compile(rb"^\s*(KFCM|KMIC|KMSP)\s+NBM\s+(?:V[\d.]+\s+)?(NBH|NBE) GUIDANCE\s+(\d\d/\d\d/\d{4})\s+(\d{4}) UTC")
WINDOW = 128 * 1024
logger = logging.getLogger(__name__)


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
    return {kind for kind in KINDS if file_key(cycle, kind) in keys}


def read_cards(lines, cycle, kind, *, stations=STATIONS, offset=0):
    """Extract complete cards and their offsets for the next run."""
    expected = set(stations)
    cards, positions = {}, {}
    station = None
    for line in lines:
        position = offset
        offset += len(line)
        if station is not None:
            if line.strip():
                body.append(line.decode("ascii").rstrip("\r\n"))
                continue
            cards[station], positions[station] = body, header_at
            if cards.keys() == expected:
                return cards, positions
            station = None
        if line.lstrip()[:4] not in (b"KFCM", b"KMIC", b"KMSP"):
            continue
        header = HEADER.match(line)
        if not header or header[1].decode() not in expected or header[2].decode() != kind:
            continue
        published = datetime.strptime((header[3] + b" " + header[4]).decode(), "%m/%d/%Y %H%M")
        if published.replace(tzinfo=timezone.utc) == cycle:
            station = header[1].decode()
            body, header_at = [], position
    missing = ", ".join(sorted(expected - cards.keys()))
    raise ValueError(f"Complete {kind} cards unavailable for {missing}")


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


def fetch_bulletin(cycle, kind, hints):
    path = file_key(cycle, kind)
    if all(isinstance(hints.get(station), int) for station in STATIONS):
        cards, positions = {}, {}
        try:
            for station in STATIONS:
                hint = hints[station]
                start = max(0, hint - WINDOW)
                with open_source(path, {"Range": f"bytes={start}-{hint + WINDOW}"}) as response:
                    if response.status != 206:
                        raise ValueError("Station offsets unavailable")
                    found, offsets = read_cards(response, cycle, kind, stations=(station,), offset=start)
                    cards[station] = parse_card(found[station], cycle, kind)
                    positions.update(offsets)
            return cards, positions
        except ValueError:
            pass  # NOAA can reorder stations between cycles.
        except HTTPError as error:
            if error.code != 416:
                raise
    with open_source(path) as response:
        cards, offsets = read_cards(response, cycle, kind)
    return {station: parse_card(card, cycle, kind) for station, card in cards.items()}, offsets


def rounded(values):
    return floor(sum(values) / len(values) + .5) if values else None


def bounded(row, field, low, high):
    item = row.get(field)
    return item if item is not None and low <= item <= high else None


def blend_conditions(rows, kind):
    from app import wind_mean

    def average(field, low, high, scale=1, *, require_all=True):
        values = [bounded(row, field, low, high) for row in rows]
        valid = [value for value in values if value is not None]
        if require_all and len(valid) != len(STATIONS):
            return None
        return rounded([value * scale for value in valid])

    reports = []
    for row in rows:
        direction = bounded(row, "WDR", 1, 36)
        reports.append({"wspd": bounded(row, "WSP", 0, 200),
                        "wdir": direction * 10 if direction is not None else None})
    wind = (wind_mean(reports, speed_digits=6) if all(report["wspd"] is not None for report in reports)
            else {"speedMph": None, "direction": None})
    speed = wind["speedMph"]
    data = {"temp": average("TMP", -95, 160), "sky": average("SKY", 0, 100),
            "speed": floor(speed + .5) if speed is not None else None,
            "direction": wind["direction"], "gust": average("GST", 0, 200, 1.150779)}
    if kind == "NBE":
        return {**data, "extreme": average("TXN", -95, 160), "precip": average("P12", 0, 100)}

    amounts = [bounded(row, "Q01", 0, 998) for row in rows]
    amount = sum(amounts) / (100 * len(STATIONS)) if all(value is not None for value in amounts) else None
    return {**data, "dew": average("DPT", -95, 120), "precip": average("P01", 0, 100), "amount": amount,
            "solar": average("SOL", 0, 200, 10),
            "base": average("LCB", 0, 700, 100, require_all=False),
            "ceiling": average("CIG", 0, 700, 100, require_all=False),
            "noCeiling": all(row.get("CIG") == -88 for row in rows)}


def blend_bulletin(cards, kind):
    valid = sorted(set.intersection(*(set(cards[station]) for station in STATIONS)))
    if len(valid) < (25 if kind == "NBH" else 14):
        raise ValueError(f"Incomplete shared {kind} times for the three airports")
    return {stamp: blend_conditions([cards[station][stamp] for station in STATIONS], kind)
            for stamp in valid}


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
    cycle = now.replace(minute=0, second=0, microsecond=0)
    published = published_cycles(previous)
    ready = {}
    for offset in range(4):
        candidate = cycle - ONE_HOUR * offset
        wanted = {kind for kind in KINDS if kind not in ready and iso(candidate) > published[kind]}
        if not wanted:
            break
        ready.update(dict.fromkeys(wanted & available(candidate), candidate))
    if not ready:
        return {"cycle": previous.get("cycle"), "status": "waiting for a newer station bulletin"}

    updates = {}
    with ThreadPoolExecutor(max_workers=len(ready)) as pool:
        downloads = {kind: pool.submit(fetch_bulletin, candidate, kind, previous.get("offsets", {}).get(kind, {}))
                     for kind, candidate in ready.items()}
        for kind, download in downloads.items():
            try:
                cards, offsets = download.result()
                updates[kind] = (iso(ready[kind]), blend_bulletin(cards, kind), offsets)
            except (OSError, ValueError):
                logger.exception("Could not prepare %s bulletin for %s", kind, ready[kind])
    if not updates:
        raise ValueError("New NBM bulletins could not be prepared")
    return save_updates(store, now, updates)


def published_cycles(snapshot):
    hourly = snapshot.get("cycle", "")
    extended = snapshot.get("extendedCycle", hourly if snapshot.get("extended") else "")
    return {"NBH": hourly, "NBE": extended}


def save_updates(store, now, updates):
    latest = store.read_json(KEY) or {}
    published = published_cycles(latest)
    changes = {kind: update for kind, update in updates.items() if update[0] > published[kind]}
    result = {**latest, "stations": list(STATIONS), "offsets": dict(latest.get("offsets", {}))}
    if "NBH" in changes:
        stamp, rows, offsets = changes["NBH"]
        hours = forward_hours(rows)
        # Preserve the overlapping current-hour forecast when CURRENT is still
        # awaiting the latest observation and the new bulletin starts at lead 1.
        preceding = {hour: row for hour, row in latest.get("hours", {}).items() if stamp <= hour < min(hours)}
        result.update(cycle=stamp, checkedAt=iso(now), hours={**preceding, **hours},
                      extendedCycle=published["NBE"], extended=latest.get("extended", {}))
        result["offsets"]["NBH"] = offsets
    if "NBE" in changes:
        stamp, rows, offsets = changes["NBE"]
        result.update(extendedCycle=stamp, extended=rows)
        result["offsets"]["NBE"] = offsets
    if changes:
        store.write_json(KEY, result)
    return {"cycle": result.get("cycle"), "stations": list(STATIONS)}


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
