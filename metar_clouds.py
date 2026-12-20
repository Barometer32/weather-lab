"""One hourly bulk METAR collection for Upper Midwest observations and maps."""
from datetime import datetime, timedelta, timezone
import gzip
from io import BytesIO
import math
import re
import xml.etree.ElementTree as ET

SOURCE_URL = "https://aviationweather.gov/data/cache/metars.cache.xml.gz"
# Original regional extent, shared by cloud ceilings and weather plots.
BOUNDS = [[40, -100], [50, -85]]
COVERS = {"CLR", "SKC", "FEW", "SCT", "BKN", "OVC", "VV", "NSC", "NCD", "CAVOK"}
# KCFE is excluded from Weather Lab because of suspect recurring cloud reports.
EXCLUDED_STATIONS = frozenset({"KCFE"})
STATION_POLICY = "airport-exclude-kcfe-v1"
SOURCE_POLICY = "airport-prefer-53-50-through-00-fallback-05"
LOOP_KEY = "live/metar-loop.json"
LOOP_VERSION = "prepared-hourly-loop-v1"
CURRENT_HOURS = 13
FALLBACK_MINUTE = 5
CURRENT_GRACE = timedelta(minutes=FALLBACK_MINUTE)
METAR_COLLECT_SCHEDULE = f"0-58/2,{FALLBACK_MINUTE} * * * *"
CURRENT_SNAPSHOT = "metar-current"


def included_station(station):
    return (bool(re.fullmatch(r"[A-Z0-9]{3,5}", station))
            and station not in EXCLUDED_STATIONS)


def in_region(row):
    return (included_station(row["station"])
            and value(row.get("lat"), 40, 50) is not None
            and value(row.get("lon"), -100, -85) is not None)


def cloud_summary(row):
    """Map the lowest ceiling, while preserving every layer for the popup."""
    layers = row.get("layers", [])
    ceilings = [layer for layer in layers if layer["cover"] in ("BKN", "OVC", "VV")]
    candidates = ceilings or layers
    layer = min(candidates, key=lambda item: (item["baseFtAGL"] is None,
                                             item["baseFtAGL"] or 0)) if candidates else None
    from app import valid_number, valid_dewpoint, wind_mean, metar_precision
    row = metar_precision(row)
    temperature = row.get("temp")
    from cloud_conditions import summarize
    return {**row, **summarize(row), "mapLayer": layer, "hasCeiling": bool(ceilings),
            "tempF": round(temperature * 9 / 5 + 32, 1) if valid_number(temperature, -90, 60) else None,
            "dewpointF": round(row["dewp"] * 9 / 5 + 32, 1) if valid_dewpoint(row) else None,
            "wind": wind_mean([row])}


def value(text, low, high):
    try:
        number = float(text)
        return number if math.isfinite(number) and low <= number <= high else None
    except (TypeError, ValueError):
        return None


def parse_reports(xml, now, hours=13):
    if xml.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=BytesIO(xml)) as file:
            xml = file.read(30_000_001)
    if len(xml) > 30_000_000:
        raise ValueError("METAR cache exceeds the expected size")
    root = ET.fromstring(xml)
    if root.find("errors") is not None and list(root.find("errors")):
        raise ValueError("AWC returned an error")
    entries = []
    for row in root.findall(".//METAR"):
        station = row.findtext("station_id", "")
        if not included_station(station):
            continue
        lat, lon = value(row.findtext("latitude"), 40, 50), value(row.findtext("longitude"), -100, -85)
        if lat is None or lon is None:
            continue
        try:
            stamp = datetime.fromisoformat(row.findtext("observation_time", "").replace("Z", "+00:00"))
            if stamp.tzinfo is None or not now-timedelta(hours=hours) <= stamp <= now:
                continue
            stamp = stamp.astimezone(timezone.utc)
        except ValueError:
            continue
        if row.findtext("metar_type", "METAR") not in ("METAR", "SPECI"):
            continue
        raw = row.findtext("raw_text", "").split(" RMK")[0]
        if re.search(r"\bNIL\b", raw):
            continue
        layers = []
        for sky in row.findall("sky_condition"):
            cover = sky.get("sky_cover", "")
            if cover == "OVX":
                cover = "VV"
            if cover not in COVERS:
                continue
            base = value(sky.get("cloud_base_ft_agl"), 0, 60000)
            if cover in ("CLR", "SKC", "NSC", "NCD", "CAVOK"):
                base = None
            if cover == "VV":
                base = value(row.findtext("vert_vis_ft"), 0, 60000) if row.findtext("vert_vis_ft") is not None else base
            layers.append({"cover": cover, "baseFtAGL": int(base) if base is not None else None,
                           "heightType": "verticalVisibility" if cover == "VV" else "cloudBase"})
        # A missing cloud group is unknown, never an invented clear sky.
        if not layers:
            clear = re.search(r"\b(CLR|SKC|NSC|NCD|CAVOK)\b", raw)
            if clear:
                layers = [{"cover": clear.group(1), "baseFtAGL": None, "heightType": "cloudBase"}]
        layers.sort(key=lambda layer: (layer["baseFtAGL"] is None, layer["baseFtAGL"] or 0))
        item = {"station": station, "lat": lat, "lon": lon, "time": stamp.isoformat().replace("+00:00", "Z"),
                "reportType": "SPECI" if raw.startswith("SPECI") else row.findtext("metar_type", "METAR"),
                "receiptTime": row.findtext("receipt_time", ""), "layers": layers,
                "rawOb": row.findtext("raw_text", ""),
                "cloudDataAvailable": bool(layers), "cloudReportAvailable": True,
                "temp": value(row.findtext("temp_c"), -90, 60),
                "dewp": value(row.findtext("dewpoint_c"), -100, 60),
                "wspd": value(row.findtext("wind_speed_kt"), 0, 200),
                "wdir": "VRB" if row.findtext("wind_dir_degrees") == "VRB" or re.search(r"\bVRB\d{2,3}(?:G\d{2,3})?KT\b", raw) else value(row.findtext("wind_dir_degrees"), 0, 360),
                "delayed": (now-stamp).total_seconds() > 5400}
        entries.append(item)
    return entries


def reports(xml, now):
    """Complete current cache for station discovery, including off-hour sites."""
    latest = {}
    for item in parse_reports(xml, now, hours=2):
        previous = latest.get(item["station"])
        if previous is None or item["time"] >= previous["time"]:
            latest[item["station"]] = item
    if not latest:
        raise ValueError("No recent Upper Midwest METAR reports are available")
    return {"stations": sorted(latest.values(), key=lambda row: row["station"]),
            "bounds": BOUNDS, "heightUnit": "feet AGL", "checkedAt": iso(now),
            "source": "NOAA Aviation Weather Center", "sourceUrl": SOURCE_URL}


def iso(moment):
    return moment.isoformat().replace("+00:00", "Z")


def snapshot(rows, now, checked_at=None):
    from app import official_report_hour, official_report_rank
    chosen = {}
    latest = now.replace(minute=0, second=0, microsecond=0)
    for row in rows:
        if not in_region(row):
            continue
        stamp = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
        if stamp < now-timedelta(hours=13):
            continue
        report = {"metarType": row["reportType"], "obsTime": stamp.timestamp(), "rawOb": row.get("rawOb", ""),
                  "receiptTime": row.get("receiptTime", "")}
        hour = official_report_hour(report, now)
        if hour is None:
            continue
        latest = max(latest, hour)
        rank = official_report_rank(report)
        key = (iso(hour), row["station"])
        if key not in chosen or rank >= chosen[key][0]:
            chosen[key] = (rank, cloud_summary(row))
    history = []
    for i in reversed(range(12)):
        hour = iso(latest-timedelta(hours=i))
        stations = sorted((item[1] for (label, _), item in chosen.items() if label == hour),
                          key=lambda row: row["station"])
        history.append({"hour": hour, "stations": stations})
    return {"version": 3, "coverage": "upper-midwest", "mode": "official-hourly", "stationPolicy": STATION_POLICY,
            "sourcePolicy": SOURCE_POLICY, "history": history, "stations": history[-1]["stations"],
            "bounds": BOUNDS, "heightUnit": "feet AGL", "checkedAt": checked_at or iso(now),
            "source": "NOAA Aviation Weather Center", "sourceUrl": "https://aviationweather.gov/data/api/"}


def ready_plot_frames(history):
    """Advance as soon as four consecutive hours have real airport reports."""
    for end in range(len(history), 3, -1):
        frames = history[end-4:end]
        if not all(frame.get("stations") for frame in frames):
            continue
        hours = [datetime.fromisoformat(frame["hour"].replace("Z", "+00:00")) for frame in frames]
        if any(b - a != timedelta(hours=1) for a, b in zip(hours, hours[1:])):
            continue
        return frames
    return []


def display_frames(history, now):
    """Plot routine observations immediately. Hold special reports until :05."""
    frames = []
    for frame in history:
        hour = datetime.fromisoformat(frame["hour"].replace("Z", "+00:00"))
        if now < hour + CURRENT_GRACE:
            stations = [row for row in frame["stations"] if row.get("reportType") == "METAR"
                        and not str(row.get("rawOb", "")).lstrip().startswith("SPECI")]
            frame = {**frame, "stations": stations}
        frames.append(frame)
    return frames


CLOUD_POLICY = "airport-40-through-59-freeze-02"
CLOUD_FIELDS = ("station", "name", "lat", "lon", "time", "reportType", "tempF", "dewpointF",
                "wind", "layers", "skyCover", "network", "source")


def cloud_frames(previous, rows, now):
    """Stage the next map during :40–:59, then seal it on the :02 collection.

    CURRENT keeps its own observation window and backfill. No later archive
    refresh may replace an airport or add one to a sealed map.
    """
    from app import receipt_timestamp
    hour = now.replace(minute=0, second=0, microsecond=0)
    last = hour if now.minute >= 2 else hour - timedelta(hours=1)
    start = last - timedelta(hours=3)
    saved = {frame["hour"]: frame for frame in previous.get("cloudFrames", [])}
    # Seed the four hours on rollout or after downtime from real observations.
    candidates = {}
    def add(row):
        if not in_region(row):
            return
        stamp = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
        if stamp.minute < 40 or stamp > now:
            return
        target = stamp.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        label = iso(target)
        if target < start or saved.get(label, {}).get("frozen"):
            return
        received = receipt_timestamp(row)
        if received > (target + timedelta(minutes=2)).timestamp():
            return
        routine = row["reportType"] == "METAR" and not row.get("rawOb", "").startswith("SPECI")
        rank = (routine and stamp.minute == 53, routine, stamp, received)
        group = candidates.setdefault(label, {})
        old = group.get(row["station"])
        if not old or rank >= old[0]:
            group[row["station"]] = (rank, row)

    if not saved:
        for frame in previous.get("history", []):
            for row in frame["stations"]:
                add(row)
    for frame in saved.values():
        if not frame["frozen"]:
            for row in frame["stations"]:
                add(row)
    for row in rows:
        # If the :02 job was missed, seal the staged batch without late additions.
        if saved and now.minute > 2 and row["time"] < iso(hour):
            continue
        add(row)
    result = []
    for offset in range(6):
        target = start + timedelta(hours=offset)
        label = iso(target)
        if saved.get(label, {}).get("frozen"):
            result.append(saved[label])
            continue
        group = candidates.get(label, {})
        if not group:
            continue
        frozen = target <= last
        stations = []
        for key in sorted(group):
            row = group[key][1]
            if frozen:
                plot = cloud_summary(row)
                row = {k: plot[k] for k in CLOUD_FIELDS if k in plot}
            stations.append(row)
        result.append({"hour": label, "stations": stations, "frozen": frozen})
    return result


def prepared_loop(data):
    """Build the compact browser payload once in the background collector."""
    checked = datetime.fromisoformat(data["checkedAt"].replace("Z", "+00:00"))
    if "cloudFrames" in data:
        frames = ready_plot_frames([frame for frame in data["cloudFrames"] if frame["frozen"]])
    else:
        frames = ready_plot_frames(display_frames(data.get("history", []), checked))
    if not frames:
        return None
    keys = CLOUD_FIELDS
    return {**{key: data[key] for key in ("bounds", "checkedAt", "coverage", "heightUnit", "mode",
                                        "source", "sourceUrl", "stationPolicy", "version") if key in data},
            "loopVersion": LOOP_VERSION, "sourcePolicy": CLOUD_POLICY if "cloudFrames" in data else SOURCE_POLICY,
            "historyPending": False,
            "history": [{"hour": frame["hour"], "airportCount": len(frame["stations"]),
                         "stations": [{key: row[key] for key in keys if key in row}
                                      for row in frame["stations"]]} for frame in frames]}


def current(data, now):
    history = display_frames(data.get("history", []), now)
    rows = [row for hour in history for row in hour["stations"]]
    # A legacy latest-only snapshot cannot supply the requested hourly history.
    if data.get("version") not in (2, 3):
        rows = data.get("stations", [])
    target = now.replace(minute=0, second=0, microsecond=0)
    # Reading the page must not invent an empty current-hour frame before
    # collection succeeds. Keep real timestamps and the previous loop intact.
    available = [datetime.fromisoformat(frame["hour"].replace("Z", "+00:00"))
                 for frame in history if any(in_region(row) for row in frame.get("stations", []))]
    available = [hour for hour in available if hour <= target]
    requested = target
    if available:
        target = max(available)
    rows = [row for row in rows if datetime.fromisoformat(row["time"].replace("Z", "+00:00")) <= target]
    result = snapshot(rows, target, data["checkedAt"])
    for frame in result["history"]:
        frame["metro"] = metro_report(frame["stations"], target, frame["hour"])
    result["metro"] = result["history"][-1]["metro"]
    result["historyPending"] = not bool(ready_plot_frames(result["history"]))
    result["pendingHour"] = iso(requested) if target < requested else None
    return {**result, "stale": data.get("stale", False)}



def metro_position():
    # Restore the original three-airport circumcenter, fixed at every hour/zoom.
    import numpy as np
    points = np.array([[44.83, -93.45], [44.88, -93.22], [45.07, -93.35]])
    scale = math.cos(math.radians(points[:, 0].mean()))
    xy = np.column_stack((points[:, 1]*scale, points[:, 0]))
    center = np.linalg.solve(2*(xy[1:]-xy[0]), (xy[1:]**2).sum(axis=1)-(xy[0]**2).sum())
    return float(center[1]), float(center[0]/scale)


def metro_report(rows, now, hour):
    from app import STATIONS, hourly_snapshot
    reports = [report_from_row(row) for row in rows if row["station"] in STATIONS]
    data = hourly_snapshot(reports, datetime.fromisoformat(hour.replace("Z", "+00:00")), now, official_window=True)
    available = data["qa"]["allStationsUsed"]
    stamps = sorted(s["observedAt"] for s in data["stations"] if s["observedAt"])
    lat, lon = metro_position()
    # Cloud cover and a ceiling are observations at a point, not averaged
    # numbers. Keep KMSP's actual cloud fields and clearly identify their source.
    cloud = next((cloud_summary(row) for row in rows if row["station"] == "KMSP"), {}) if available else {}
    return {"station": "METRO", "lat": lat, "lon": lon, "isMetro": True,
            "available": available, "hour": hour,
            "tempF": data["tempF"] if available else None,
            "dewpointF": data["dewpointF"] if available else None,
            "wind": data["wind"] if available else {"speedMph": None, "speedKnots": None, "direction": None},
            "time": stamps[-1] if stamps else None,
            "oldestObservedAt": stamps[0] if stamps else None,
            "qa": data["qa"], "contributors": data["stations"],
            "layers": cloud.get("layers", []), "cloudLayers": cloud.get("cloudLayers", []),
            "skyCover": cloud.get("skyCover"), "ceiling": cloud.get("ceiling"),
            "hasCeiling": cloud.get("hasCeiling", False),
            "cloudSource": "KMSP" if cloud else None}


def report_from_row(row):
    return {**row, "icaoId": row["station"], "metarType": row["reportType"],
            "obsTime": datetime.fromisoformat(row["time"].replace("Z", "+00:00")).timestamp()}


def observation_reports(data):
    """Use the very same selected regional reports for the three-site average."""
    from app import STATIONS
    return [report_from_row(row)
            for hour in data.get("history", []) for row in hour["stations"]
            if row["station"] in STATIONS]


def current_hour_slots(now):
    target = now.replace(minute=0, second=0, microsecond=0)
    return [target - timedelta(hours=i) for i in range(CURRENT_HOURS)]


def latest_complete_hour(complete, target):
    label = max((hour for hour in complete if hour <= iso(target)), default=None)
    return datetime.fromisoformat(label.replace("Z", "+00:00")) if label else None


def prepare_current_history(data, previous, now, archive=()):
    """Keep complete CURRENT averages independent of the changing map archive."""
    from app import hourly_snapshot, primary_hourly_report, receipt_timestamp
    slots = current_hour_slots(now)
    saved = previous.get("currentHistory")
    complete = {row["hour"]: row for row in saved or [] if row["available"]}
    reports = observation_reports(data)
    legacy = observation_reports(previous)
    historical = [*reports, *legacy, *archive]
    policy_changed = data.get("sourcePolicy") == SOURCE_POLICY and previous.get("sourcePolicy") != SOURCE_POLICY
    # An incomplete current hour can leave the display one hour behind.
    slots.append(slots[-1] - timedelta(hours=1))
    for hour in slots:
        label = iso(hour)
        revising_current = hour == slots[0] and now < hour + CURRENT_GRACE
        if label in complete and not (revising_current or policy_changed):
            continue
        candidates = historical
        if hour == slots[0]:
            cutoff = (hour + CURRENT_GRACE).timestamp()
            candidates = [report for report in candidates if receipt_timestamp(report) <= cutoff]
            if revising_current:
                candidates = [report for report in candidates if primary_hourly_report(report)]
        result = hourly_snapshot(candidates, hour, now, mean_digits=3, official_window=True)
        if result["qa"]["allStationsUsed"]:
            complete[label] = {key: result[key] for key in ("hour", "tempF", "dewpointF", "wind")}
            complete[label]["available"] = True
    latest = latest_complete_hour(complete, slots[0])
    if latest is None:
        return []
    return [complete[iso(hour)] for hour in current_hour_slots(latest) if iso(hour) in complete]


def current_hourly_view(data, now):
    target = now.replace(minute=0, second=0, microsecond=0)
    prepared = "currentHistory" in data
    saved = data["currentHistory"] if prepared else prepare_current_history(data, data, now)
    by_hour = {row["hour"]: row for row in saved if row["available"]}
    latest = latest_complete_hour(by_hour, target)
    slots = current_hour_slots(latest) if latest is not None else []
    history = [by_hour.get(iso(hour), {"hour": iso(hour), "available": False,
                                      "tempF": None, "dewpointF": None, "wind": None}) for hour in slots]
    cutoff = target + CURRENT_GRACE
    pending = latest != target and now < cutoff
    next_hour = target + timedelta(hours=1)
    if now < cutoff:
        next_check = min(now + timedelta(minutes=2), cutoff)
    elif latest != target and now < cutoff + timedelta(minutes=1):
        # The scheduled collector may still be publishing the :05 snapshot.
        next_check = now + timedelta(seconds=15)
    elif latest != target or any(not row["available"] for row in history):
        next_check = min(now + timedelta(minutes=2), next_hour)
    else:
        next_check = next_hour
    return {"history": history, "pending": pending, "prepared": prepared, "stale": data.get("stale", False),
            "serverTime": iso(now), "nextCheckAt": iso(next_check)}


def collect(download, now, previous=None):
    """Refresh recent hours; repair a missing viewer window after an outage."""
    from metar_history import fetch_history, fetch_metro_reports
    previous = previous or {}
    target = now.replace(minute=0, second=0, microsecond=0)
    # Two hours suffice during steady operation. A shutdown or a new bucket
    # can leave the four-hour viewer empty despite current reports arriving.
    # Fetch five real hours on recovery, including a complete preceding loop
    # if the newest hour is still arriving. Never invent or copy missing hours.
    recent = ready_plot_frames(previous.get("history", [])[-4:])
    healthy = recent and recent[-1]["hour"] >= iso(target - timedelta(hours=1))
    policy_changed = previous.get("sourcePolicy") != SOURCE_POLICY
    hours = 2 if healthy and not policy_changed else 5
    retained = [row for frame in previous.get("history", [])
                for row in frame.get("stations", []) if in_region(row)]
    data = None
    rows = []
    if healthy and not policy_changed:
        try:
            # The bulk file is much faster than querying every airport batch.
            rows = parse_reports(download(SOURCE_URL), now)
            if now < target + CURRENT_GRACE + timedelta(minutes=2):
                try:
                    rows.extend(fetch_metro_reports(download, now))
                except (OSError, ValueError, ET.ParseError):
                    pass
            candidate = snapshot(retained+rows, target, iso(now))
            fresh = snapshot(rows, target, iso(now))
            if fresh["stations"] and candidate["history"][-1]["hour"] == iso(target) and ready_plot_frames(candidate["history"][-4:]):
                data = candidate
        except (OSError, ValueError, EOFError, ET.ParseError):
            # A failed/partial bulk file must not erase the saved history.
            pass
    feed = "awc-bulk-cache" if data else "awc-hourly-archive"
    if data is None:
        archive = fetch_history(download, now, hours=hours)
        rows.extend(archive["reports"])
        data = snapshot(retained+rows, target, iso(now))
    if not data["stations"]:
        raise ValueError("No official airport reports in the completed hour's :50–:00 window; previous data retained")
    data["cloudFrames"] = cloud_frames(previous, rows, now)
    data["observationReports"] = observation_reports(data)
    data["collectionMode"] = "official-hourly-archive"
    data["collectionFeed"] = feed
    data["hourlyTarget"] = iso(target)
    return data

