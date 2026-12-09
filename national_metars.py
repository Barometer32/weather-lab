"""Hourly individual METARs for the 50-state plots and contour maps."""
from datetime import datetime, timedelta
import logging
from xml.etree.ElementTree import ParseError

from metar_clouds import SOURCE_URL, iso, parse_reports, ready_plot_frames

KEY = "live/metar-usa.json"
REGIONS = {
    "lower48": [[24, -125.5], [50, -66]],
    "alaska": [[50, -191], [72, -129]],
    "hawaii": [[18.5, -161], [23, -154]],
}


def region_for(station, lat, lon):
    if station.startswith("K"):
        area = "lower48"
    elif station.startswith(("PA", "PF", "PO", "PP")):
        area = "alaska"
        if lon > 0:
            lon -= 360
    elif station.startswith("PH"):
        area = "hawaii"
    else:
        return None
    (south, west), (north, east) = REGIONS[area]
    return area if south <= lat <= north and west <= lon <= east else None


def parse_us(xml, now, hours=13):
    return parse_reports(xml, now, hours, location=region_for)


def normalize(report, stamp, area):
    from app import metar_precision, valid_dewpoint, valid_number, wind_mean
    report = metar_precision(report)
    lat, lon, temperature = report["lat"], report["lon"], report["temp"]
    if area == "alaska" and lon > 0:
        lon -= 360
    temp_f = round(temperature * 9 / 5 + 32, 1) if valid_number(temperature, -90, 60) else None
    return {"station": report["station"], "lat": lat, "lon": lon, "region": area, "time": iso(stamp),
            "reportType": "METAR", "receiptTime": report.get("receiptTime", ""), "tempF": temp_f,
            "dewpointF": round(report["dewp"] * 9 / 5 + 32, 1) if valid_dewpoint(report) else None,
            "slpHpa": report.get("slpHpa"), "wind": wind_mean([report])}


def merge(previous, reports, now):
    from app import routine_hour, routine_report_rank
    target = now.replace(minute=0, second=0, microsecond=0)
    earliest = target - timedelta(hours=4)
    by_hour = {frame["hour"]: {r["station"]: r for r in frame["stations"]}
               for frame in previous if iso(earliest) <= frame["hour"] <= iso(target)}
    for row in reports:
        stamp = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
        report = {**row, "obsTime": stamp.timestamp(), "metarType": row["reportType"]}
        hour = routine_hour(report, now)
        if hour is None or not earliest <= hour <= target:
            continue
        area = region_for(row["station"], row["lat"], row["lon"])
        if not area:
            continue
        stations = by_hour.setdefault(iso(hour), {})
        old = stations.get(row["station"])
        if old:
            observed = datetime.fromisoformat(old["time"].replace("Z", "+00:00")).timestamp()
            if routine_report_rank({**old, "obsTime": observed}, hour) < routine_report_rank(report, hour):
                continue
        stations[row["station"]] = normalize(row, stamp, area)
    return [{"hour": hour, "stations": sorted(stations.values(), key=lambda report: report["station"])}
            for hour, stations in sorted(by_hour.items())]


def collect(store, download, now):
    from metar_history import fetch_history
    previous = store.read_json(KEY) or {}
    history = previous.get("history", [])
    rows = parse_us(download(SOURCE_URL), now, hours=2)
    if not rows:
        raise ValueError("No current US METARs returned")
    candidate = merge(history, rows, now)
    complete = ready_plot_frames(candidate)
    archive_checked = previous.get("archiveCheckedAt")
    cutoff = iso(now - timedelta(minutes=10))
    if (not complete or complete[-1]["hour"] < iso(now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1))) and (
            not archive_checked or archive_checked < cutoff):
        archive_checked = iso(now)
        ids = sorted({row["station"] for row in rows})
        try:
            archive = fetch_history(download, now, hours=5, station_ids=ids, parser=parse_us, batch_size=65)
            candidate = merge(candidate, archive["reports"], now)
            candidate = merge(candidate, rows, now)
        except (OSError, ValueError, ParseError):
            # Keep live checks progressing during an unavailable archive backfill.
            logging.getLogger(__name__).exception("Could not seed US METAR history")
    if not candidate:
        raise ValueError("No routine US METARs were available for the hourly window")
    store.write_json(KEY, {"checkedAt": iso(now), "archiveCheckedAt": archive_checked, "history": candidate})
    return len(ready_plot_frames(candidate))
