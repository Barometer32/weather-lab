"""Twin Cities observations and MPX radar. Run locally: python app.py."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import json
import gzip
import logging
import math
import os
import re
import threading
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from flask import Flask, Response, jsonify, request, send_from_directory, render_template
from werkzeug.security import safe_join
import numpy as np
from PIL import Image
from realtime import get_store
from native_radar import VERSION as NATIVE_VERSION, SITES as RADAR_SITES

app = Flask(__name__, static_folder="static", template_folder="static")
@app.after_request
def disable_device_location(response):
    # None of the weather pages need access to the visitor's device location.
    response.headers["Permissions-Policy"] = "geolocation=()"
    return response


@lru_cache(maxsize=40)
def compressed_static(path, modified):
    encoded = gzip.compress(Path(path).read_bytes(), compresslevel=6, mtime=0)
    return encoded, sha256(encoded).hexdigest()


@app.before_request
def serve_compressed_scripts_and_styles():
    filename = (request.view_args or {}).get("filename", "")
    suffix = Path(filename).suffix
    if request.endpoint != "static" or request.method not in ("GET", "HEAD") or request.headers.get("Range"):
        return None
    mimetypes = {".js": "text/javascript", ".css": "text/css"}
    if suffix not in mimetypes or request.accept_encodings["gzip"] <= 0:
        return None
    path = safe_join(app.static_folder, filename)
    if path is None:
        return None
    try:
        encoded, etag = compressed_static(path, Path(path).stat().st_mtime_ns)
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return None
    response = Response(encoded, mimetype=mimetypes[suffix])
    response.headers["Content-Encoding"] = "gzip"
    response.headers["Cache-Control"] = "public, max-age=86400" if request.args.get("v") else "no-cache"
    response.set_etag(etag)
    return response.make_conditional(request)


@app.after_request
def vary_static_encoding(response):
    filename = (request.view_args or {}).get("filename", "")
    if request.endpoint == "static" and Path(filename).suffix in {".js", ".css"}:
        response.vary.add("Accept-Encoding")
    return response


UTC = timezone.utc
STATIONS = {"KFCM": "Flying Cloud", "KMSP": "Minneapolis–St. Paul", "KMIC": "Crystal"}
OBSERVATION_CHECK_MINUTES = (0,)
IEM = "https://mesonet.agron.iastate.edu"
# Reflectivity color stops sampled from the user's COD reference, starting at
# 10 dBZ. Interpolation follows each 0.5 dBZ data code; no rain-rate conversion.
PALETTE = [(10, "#02621e"), (15, "#117f26"), (20, "#24a32f"),
           (25, "#36c538"), (30, "#4ae942"), (31.5, "#50f346"),
           (31.51, "#fffb27"), (35, "#ffe524"), (40, "#ffb51c"),
           (45, "#ff8815"), (50, "#ff580e"), (55, "#ff2606"),
           (60, "#f00000"), (64.99, "#a40000"), (65, "#e600c8"),
           (70, "#f349e4"), (75, "#e88df8"), (79.99, "#bdbeff"),
           (80, "#00d5d0")]
RENDER_VERSION = "cod-gradient-v7-native"
_cache, _locks = {}, {}
_lock_guard = threading.Lock()


def utcnow():
    return datetime.now(UTC)


def iso(t):
    return t.isoformat().replace("+00:00", "Z")


def download(url, *, timeout=20):
    req = Request(url, headers={"User-Agent": "Weather-Lab (https://github.com/Barometer32/weather-lab)"})
    with urlopen(req, timeout=timeout) as response:
        return response.read(8_000_000)


def cached(key, seconds, loader):
    # One upstream request per cache key even with simultaneous browser requests.
    with _lock_guard:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        entry = _cache.get(key)
        if entry and time.monotonic() - entry[0] < seconds:
            return entry[1]
        value = loader()
        _cache[key] = (time.monotonic(), value)
        return value


def get_reports():
    url = "https://aviationweather.gov/api/data/metar?" + urlencode(
        {"ids": ",".join(STATIONS), "format": "json", "hours": 16})
    return cached("metar", 300, lambda: json.loads(download(url)))


def valid_number(value, minimum, maximum):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and minimum <= value <= maximum


def valid_dewpoint(report):
    value, temperature = report.get("dewp"), report.get("temp")
    # Allow half a degree for reported-value rounding near saturation.
    return valid_number(value, -100, 60) and (not valid_number(temperature, -90, 60)
                                            or value <= temperature + 0.5)


def quality_summary(chosen):
    checks = {"temperature": 0, "dewpoint": 0, "wind": 0}
    used = 0
    for report in chosen:
        passed = {"temperature": valid_number(report.get("temp"), -90, 60),
                  "dewpoint": valid_dewpoint(report),
                  "wind": valid_number(report.get("wspd"), 0, 200) and (
                      report.get("wspd") == 0 or report.get("wdir") == "VRB"
                      or valid_number(report.get("wdir"), 0, 360))}
        for field, ok in passed.items():
            checks[field] += int(ok)
        used += int(all(passed.values()))
    all_used = used == len(STATIONS)
    return {"status": "passed" if all_used else "incomplete",
            "stationsUsed": used, "stationsAvailable": len(chosen),
            "stationsExpected": len(STATIONS), "allStationsUsed": all_used,
            "checks": checks}


def average(values):
    return round(sum(values) / len(values), 1) if values else None


def wind_mean(reports, *, speed_digits=1):
    speeds = [r["wspd"] for r in reports if valid_number(r.get("wspd"), 0, 200)]
    vectors = []
    for r in reports:
        speed, direction = r.get("wspd"), r.get("wdir")
        if not valid_number(speed, 0, 200):
            continue
        if speed == 0:
            vectors.append((0, 0))
        elif valid_number(direction, 0, 360):
            rad = math.radians(direction)
            vectors.append((speed * math.sin(rad), speed * math.cos(rad)))
    # Mean speed is scalar; direction is speed-weighted circular, never arithmetic.
    direction = None
    if vectors:
        u, v = (sum(x[i] for x in vectors) for i in range(2))
        if math.hypot(u, v) > 0.01:
            direction = round(math.degrees(math.atan2(u, v)) % 360)
    return {"speedMph": round(sum(speeds) / len(speeds) * 1.150779, speed_digits) if speeds else None,
            "speedKnots": round(sum(speeds) / len(speeds), 1) if speeds else None,
            "variable": any(r.get("wdir") == "VRB" for r in reports),
            "direction": direction, "speedCount": len(speeds), "directionCount": len(vectors)}


def routine_hour(report, as_of, *, first_minute=45):
    """Label the scheduled :53 METAR with the following hour; exclude SPECIs."""
    if report.get("metarType") != "METAR" or str(report.get("rawOb", "")).startswith("SPECI"):
        return None
    stamp = report.get("obsTime")
    if not valid_number(stamp, 0, as_of.timestamp()):
        return None
    observed = datetime.fromtimestamp(stamp, UTC)
    # Permit small changes in the routine reporting minute, never other reports.
    if not first_minute <= observed.minute <= 59:
        return None
    return (observed + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)


def receipt_timestamp(report):
    try:
        return datetime.fromisoformat(report.get("receiptTime", "").replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return 0


def routine_report_rank(report, target):
    expected = (target - timedelta(minutes=7)).timestamp()
    return abs(report["obsTime"] - expected), -report["obsTime"], -receipt_timestamp(report)


def official_report_hour(report, as_of):
    """Label official reports observed from :50 through the hour itself."""
    raw = str(report.get("rawOb", "")).strip()
    if report.get("metarType") not in ("METAR", "SPECI") or re.search(r"\bNIL\b", raw.partition(" RMK")[0]):
        return None
    stamp = report.get("obsTime")
    if not valid_number(stamp, 0, as_of.timestamp()):
        return None
    observed = datetime.fromtimestamp(stamp, UTC)
    hour = observed.replace(minute=0, second=0, microsecond=0)
    if observed == hour:
        return hour
    if observed.minute >= 50:
        return hour + timedelta(hours=1)
    return None


def official_report_rank(report):
    return primary_hourly_report(report), report["obsTime"], receipt_timestamp(report)


def primary_hourly_report(report):
    stamp = report.get("obsTime")
    return (report.get("metarType") == "METAR"
            and not str(report.get("rawOb", "")).lstrip().startswith("SPECI")
            and isinstance(stamp, (int, float)) and stamp // 60 % 60 == 53)


def hourly_snapshot(reports, target, as_of, *, mean_digits=1, official_window=False):
    chosen = []
    report_hour = official_report_hour if official_window else routine_hour
    for station in STATIONS:
        eligible = [r for r in reports if r.get("icaoId") == station
                    and report_hour(r, as_of) == target]
        if eligible:
            selected = (max(eligible, key=official_report_rank) if official_window else
                        min(eligible, key=lambda r: routine_report_rank(r, target)))
            chosen.append(metar_precision(selected))
    return summarize(chosen, target, mean_digits=mean_digits)


def metar_precision(report, *, fallback=True):
    """Read the METAR T remark, optionally retaining body values when absent."""
    result = dict(report)
    if not fallback:
        result.update(temp=None, dewp=None)
    remarks = str(report.get("rawOb", "")).partition(" RMK")[2]
    match = re.search(r"\bT([01])(\d{3})(?:([01])(\d{3}))?\b", remarks)
    if match:
        result["temp"] = int(match[2]) / 10 * (-1 if match[1] == "1" else 1)
        if match[3] is not None:
            result["dewp"] = int(match[4]) / 10 * (-1 if match[3] == "1" else 1)
    return result


def summarize(chosen, target, *, mean_digits=1):
    temps = [r["temp"] for r in chosen if valid_number(r.get("temp"), -90, 60)]
    dewpoints = [r["dewp"] for r in chosen if valid_dewpoint(r)]
    temp_c = sum(temps) / len(temps) if temps else None
    dew_c = sum(dewpoints) / len(dewpoints) if dewpoints else None
    pressure = [r["altim"] for r in chosen if valid_number(r.get("altim"), 800, 1100)]
    stations = []
    for code, name in STATIONS.items():
        r = next((r for r in chosen if r["icaoId"] == code), None)
        stations.append({"code": code, "name": name, "available": r is not None,
            "observedAt": iso(datetime.fromtimestamp(r["obsTime"], UTC)) if r else None,
            "tempF": round(r["temp"] * 9 / 5 + 32, 1) if r and valid_number(r.get("temp"), -90, 60) else None,
            "dewpointF": round(r["dewp"] * 9 / 5 + 32, 1) if r and valid_dewpoint(r) else None,
            "cloudCover": r.get("cover") if r else None, "weather": r.get("wxString") if r else None,
            "rawMetar": r.get("rawOb") if r else None})
    return {"hour": iso(target), "tempC": temp_c, "dewpointC": dew_c,
            "tempF": round(temp_c * 9 / 5 + 32, mean_digits) if temp_c is not None else None,
            "dewpointF": round(dew_c * 9 / 5 + 32, mean_digits) if dew_c is not None else None,
            "pressureHpa": average(pressure), "wind": wind_mean(chosen, speed_digits=mean_digits), "count": len(chosen),
            "tempCount": len(temps), "dewpointCount": len(dewpoints), "stations": stations,
            "qa": quality_summary(chosen)}


def observations(reports=None, now=None, rapid_reports=None):
    now = now or utcnow()
    reports = get_reports() if reports is None else reports
    # Display a routine report as soon as received, using its rounded hour label.
    # An outage must not leave an old complete hour looking current indefinitely.
    current_hour = now.replace(minute=0, second=0, microsecond=0)
    hours = [routine_hour(r, now) for r in reports if r.get("icaoId") in STATIONS]
    target = max([current_hour] + [hour for hour in hours if hour is not None])
    history = [hourly_snapshot(reports, target - timedelta(hours=i), now) for i in range(12)]
    current = dict(history[0])
    stamps = [s["observedAt"] for s in current["stations"] if s["observedAt"]]
    current.update(available=current["qa"]["allStationsUsed"], hourlyRoutine=True,
                   observedAt=max(stamps, default=None), newestObservedAt=max(stamps, default=None),
                   oldestObservedAt=min(stamps, default=None),
                   missingStations=[s["code"] for s in current["stations"] if not s["available"]])
    if not current["available"]:
        current.update(tempF=None, dewpointF=None, tempC=None, dewpointC=None,
                       wind={"speedMph": None, "speedKnots": None, "direction": None})
    return {"fetchedAt": iso(now), "current": current, "history": history,
            "method": "Shared hourly METAR archive pull at :00; routine report nearest :53 within :45–:59, labeled with the following hour; T-remark precision preferred; Fahrenheit conversion after equal averaging.",
            "source": "NOAA Aviation Weather Center routine METARs"}


def scans_in_window(scans, now):
    start = now - timedelta(hours=2)
    times = set()
    for scan in scans:
        try:
            stamp = datetime.fromisoformat(scan["ts"].replace("Z", "+00:00"))
            if stamp.tzinfo is not None and start <= stamp <= now:
                times.add(stamp)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return [{"time": iso(t), "id": t.strftime("%Y%m%d%H%M")} for t in sorted(times)]


def get_scans(now=None):
    now = now or utcnow()
    def load():
        query = urlencode({"operation": "list", "radar": "MPX", "product": "N0B",
            "start": (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%MZ"),
            "end": now.strftime("%Y-%m-%dT%H:%MZ")})
        data = json.loads(download(IEM + "/json/radar.py?" + query))
        return data.get("scans", [])
    # Refilter cached results so an old frame cannot extend the two-hour window.
    return scans_in_window(cached("radar-scans", 120, load), now)


def raw_radar(scan_id):
    if not re.fullmatch(r"\d{12}", scan_id):
        raise ValueError("Invalid scan")
    t = datetime.strptime(scan_id, "%Y%m%d%H%M").replace(tzinfo=UTC)
    base = f"{IEM}/archive/data/{t:%Y/%m/%d}/GIS/ridge/MPX/N0B/MPX_N0B_{scan_id}"
    return download(base + ".png"), download(base + ".wld")


def recolor_and_project(png, worldfile):
    image = Image.open(BytesIO(png))
    if image.mode != "P":
        raise ValueError("Radar source format changed: indexed PNG required")
    # IEM N0B PNG indexes retain Level III data codes: 0/1 missing; 2 = -32 dBZ,
    # each subsequent index adds 0.5 dBZ. Classify data indexes, not RGB guesses.
    codes = np.asarray(image)
    dbz = (codes.astype(float) - 2) * 0.5 - 32
    rgba = np.zeros((*codes.shape, 4), dtype=np.uint8)
    stops = np.array([p[0] for p in PALETTE])
    colors = np.array([[int(color[i:i+2], 16) for i in (1, 3, 5)] for _, color in PALETTE])
    visible = (codes >= 2) & (dbz >= 10)
    for channel in range(3):
        rgba[:, :, channel][visible] = np.rint(np.interp(dbz[visible], stops, colors[:, channel])).astype(np.uint8)
    rgba[:, :, 3][visible] = 220
    dx, rot1, rot2, dy, x0, y0 = map(float, worldfile.decode().split())
    if rot1 != 0 or rot2 != 0 or dx <= 0 or dy >= 0:
        raise ValueError("Unsupported radar georeferencing")
    height, width = codes.shape
    west, east = x0 - dx / 2, x0 + dx * (width - 0.5)
    north, south = y0 - dy / 2, y0 + dy * (height - 0.5)
    # Reproject latitude-linear image rows to Web Mercator for Leaflet alignment.
    merc = lambda lat: math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    ys = merc(north) + (np.arange(height) + 0.5) / height * (merc(south) - merc(north))
    lats = np.degrees(2 * np.arctan(np.exp(ys)) - np.pi / 2)
    rows = np.clip(np.rint((lats - y0) / dy).astype(int), 0, height - 1)
    projected = Image.fromarray(rgba[rows], "RGBA")
    # Retain the source raster dimensions and nearest-source-cell projection.
    # No antialiasing, extra display pixels, or blending of neighboring echoes.
    output = BytesIO()
    projected.save(output, format="PNG", optimize=True)
    return output.getvalue(), [[south, west], [north, east]]


@lru_cache(maxsize=128)
def radar_frame(scan_id):
    return recolor_and_project(*raw_radar(scan_id))


def radar_manifest(scans, now):
    return {"frames": scans, "palette": [{"dbz": value, "color": color} for value, color in PALETTE],
            "renderVersion": RENDER_VERSION, "windowStart": iso(now - timedelta(hours=2)),
            "windowEnd": iso(now), "product": "N0B", "elevationDegrees": 0.5,
            "source": "NWS MPX N0B via Iowa Environmental Mesonet"}


def prepared_snapshot(name, max_age):
    store = get_store()
    if store is None:
        return None
    ttl = 3 if name.startswith("satellite-") else 10
    data = cached("prepared-" + name, ttl, lambda: store.read_json(f"live/{name}.json"))
    if not data:
        raise ValueError("Background collector has not prepared data yet")
    data = dict(data)
    checked = datetime.fromisoformat(data["checkedAt"].replace("Z", "+00:00"))
    data["stale"] = (utcnow() - checked).total_seconds() > max_age
    return data


def prepared_hourly_snapshot(name):
    data = prepared_snapshot(name, 3600)
    if data is None:
        return None
    now = utcnow()
    # Allow two minutes for the shared hourly bulk download to finish.
    cutoff = now - timedelta(minutes=2)
    hour = now.replace(minute=0, second=0, microsecond=0)
    expected = max(hour-timedelta(hours=offset)+timedelta(minutes=minute)
                   for offset in (0, 1) for minute in OBSERVATION_CHECK_MINUTES
                   if hour-timedelta(hours=offset)+timedelta(minutes=minute) <= cutoff)
    checked = datetime.fromisoformat(data["checkedAt"].replace("Z", "+00:00"))
    data["stale"] = checked < expected
    return data


def local_hourly_metars(now):
    from metar_clouds import collect
    # Local development also shares its source between the two API routes.
    hour = now.replace(minute=0, second=0, microsecond=0)
    entry = _cache.get("local-hourly-metars")
    if entry and entry[1].get("checkedAt", "") < iso(hour):
        _cache.pop("local-hourly-metars", None)
    return cached("local-hourly-metars", 3600, lambda: collect(download, now))


def get_forecast(now=None, *, failures=None):
    from nws_forecast import (FORECAST_URL, JSON_FEED, SOURCE_URL, POINT_URL, normalize_forecast,
                              normalize_text_forecast, point_forecast_url, normalize_point_forecast)
    now = now or utcnow()

    def point():
        url = cached("hopkins-point-url", 86400, lambda: point_forecast_url(json.loads(download(POINT_URL))))
        return normalize_point_forecast(json.loads(download(url)), now, url)

    def fetch():
        sources = (
            ("text", lambda: normalize_text_forecast(download(SOURCE_URL).decode("utf-8"), now)),
            ("json", lambda: {**normalize_forecast(json.loads(download(FORECAST_URL)), now),
                              "forecastFeed": JSON_FEED}),
            ("point", point),
        )
        for name, loader in sources:
            try:
                return loader()
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                app.logger.warning("NWS %s forecast unavailable: %s", name, error)
                if failures is not None:
                    reason = getattr(error, "code", None) or ("network" if isinstance(error, OSError) else "invalid")
                    failures[name] = reason
                if name == "point":
                    raise

    return cached("nws-forecast", 300, fetch)


@app.get("/")
def index():
    # Home renders without fetching weather reports.
    return render_template("index.html"), 200, {"Cache-Control": "no-store"}


@app.get("/api/current")
def current_api():
    from metar_clouds import CURRENT_SNAPSHOT, current_hourly_view
    headers = {"Cache-Control": "no-store"}
    try:
        try:
            data = prepared_hourly_snapshot(CURRENT_SNAPSHOT)
        except (OSError, ValueError):
            data = None
        if not data or "currentHistory" not in data:
            data = prepared_hourly_snapshot("metar-clouds")
        if not data or data.get("version") not in (2, 3):
            raise ValueError("Prepared hourly METAR history is unavailable")
        return jsonify(current_hourly_view(data, utcnow())), 200, headers
    except ValueError:
        return jsonify(error="Hourly airport reports are being prepared."), 503, headers
    except Exception:
        app.logger.exception("Prepared Twin Cities observations unavailable")
        return jsonify(error="Hourly airport reports are temporarily unavailable."), 502, headers


@app.get("/api/forecast")
def forecast_api():
    try:
        from nws_forecast import FORECAST_VERSION, current_periods, text_forecast_only
        now = utcnow()
        data = prepared_snapshot("forecast", 2100)
        if data is None and os.environ.get("WEATHER_PREPARED_ONLY") == "true":
            return jsonify(error="The background forecast is being prepared."),503,{"Cache-Control":"no-store"}
        data = data or get_forecast(now)
        if data.get("forecastVersion") != FORECAST_VERSION:
            return jsonify(error="The matching NWS webpage forecast is being prepared. Please refresh shortly."), 503
        periods = current_periods(data["periods"], now)
        if not periods:
            return jsonify(error="No current forecast periods remain. Background updates may be delayed."), 503
        if data.get("stale") and get_store() is not None:
            # A failed attempt must never reset the freshness of the saved forecast.
            try:
                failure = cached("forecast-failure", 30, lambda: get_store().read_json("live/forecast-failure.json"))
                if failure and failure["attemptedAt"] > data["checkedAt"]:
                    data["lastFailedAttempt"] = failure
            except Exception:
                app.logger.warning("Forecast diagnostics unavailable")
        return jsonify(text_forecast_only(data, periods)), 200, {"Cache-Control": "no-store"}
    except Exception:
        app.logger.exception("NWS forecast unavailable")
        return jsonify(error="The NWS forecast is unavailable. Please try again shortly."), 502


@app.get("/api/satellite/<product>")
def satellite_api(product):
    from satellite import DEFAULT_PRODUCT, PRODUCTS, page_url, parse_loop, latest_frames, frame_window
    if product not in PRODUCTS:
        return jsonify(error="Unknown satellite product."), 404
    try:
        data = prepared_snapshot("satellite-" + product, 900)
        if data:
            data.pop("boundarySources", None)
            data.update(PRODUCTS[product], defaultProduct=DEFAULT_PRODUCT)
            data["products"] = [{"id": key, "label": value["label"]} for key, value in PRODUCTS.items()]
            now = utcnow()
            data["frames"] = latest_frames(data["frames"],now)
            data.update(frame_window(data["frames"],now))
            return jsonify(data), 200, {"Cache-Control":"no-store"}
        if os.environ.get("WEATHER_PREPARED_ONLY") == "true":
            return jsonify(error="The background satellite images are being prepared."),503,{"Cache-Control":"no-store"}
        html = cached("satellite-" + product, 120, lambda: download(page_url(product)).decode())
        return jsonify(parse_loop(html, product, utcnow()))
    except Exception:
        app.logger.exception("Satellite loop unavailable")
        return jsonify(error="Satellite imagery is unavailable. Please try Refresh images."), 502


@app.get("/api/station-plots")
def station_plots_api():
    from metar_clouds import current, ready_plot_frames, LOOP_VERSION, SOURCE_POLICY, prepared_loop
    try:
        now = utcnow()
        compact = request.args.get("view") == "loop"
        if compact:
            # The collector has already selected, validated and slimmed these
            # four hours. Opening the page never rebuilds the regional archive.
            try:
                saved = prepared_hourly_snapshot("metar-loop")
            except ValueError:
                saved = None
            if saved and saved.get("loopVersion") == LOOP_VERSION and len(saved.get("history", [])) == 4:
                latest = datetime.fromisoformat(saved["history"][-1]["hour"].replace("Z", "+00:00"))
                stale = saved.get("stale", False) or latest < now.replace(minute=0, second=0, microsecond=0)-timedelta(hours=1)
                response = jsonify({**saved, "stale": stale, "serverTime": iso(now)})
                response.headers["Cache-Control"] = "no-store"
                response.headers["Vary"] = "Accept-Encoding"
                if request.accept_encodings["gzip"] > 0 and len(response.data) >= 10_000:
                    response.set_data(gzip.compress(response.data, compresslevel=3))
                    response.headers["Content-Encoding"] = "gzip"
                return response
        data = prepared_hourly_snapshot("metar-clouds")
        if data is None:
            return jsonify(error="Hourly airport reports are being prepared."), 503
        if compact and "cloudFrames" in data:
            loop = prepared_loop(data)
            if not loop:
                return jsonify(error="Frozen airport maps are being prepared."), 503, {"Cache-Control": "no-store"}
            return jsonify({**loop, "stale": data.get("stale", False), "serverTime": iso(now)}), 200, {"Cache-Control": "no-store"}
        result = current(data, now)
        result["sourcePolicy"] = SOURCE_POLICY
        result["serverTime"] = iso(now)
        if compact:
            # Do not send the archive hours the interactive four-frame viewer never uses.
            result["history"] = ready_plot_frames(result["history"])
            if not result["history"]:
                return jsonify(error="Hourly map history is recovering in the background. Four consecutive report hours are not ready yet.",
                               historyPending=True), 503, {"Cache-Control": "no-store"}
        # No mesonet merge or synthetic three-airport plot in this map.
        result.pop("metro", None)
        for frame in result["history"]:
            frame.pop("metro", None)
            frame["airportCount"] = len(frame["stations"])
            # Send only the values used by the four displays, rather than
            # repeating raw reports and derived cloud metadata in every row.
            frame["stations"] = [{key:row[key] for key in (
                "station","name","lat","lon","time","reportType","tempF","dewpointF",
                "wind","layers","skyCover","network","source") if key in row} for row in frame["stations"]]
        if compact:
            result.pop("stations", None)
        else:
            result["stations"] = result["history"][-1]["stations"]
        response = jsonify(result)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "Accept-Encoding"
        if request.accept_encodings["gzip"] > 0 and len(response.data) >= 10_000:
            response.set_data(gzip.compress(response.data, compresslevel=3))
            response.headers["Content-Encoding"] = "gzip"
        return response
    except Exception:
        app.logger.exception("Prepared regional observations unavailable")
        return jsonify(error="Station plots are unavailable. Please refresh shortly."), 502


@app.get("/api/metar-clouds")
def metar_clouds_api():
    from metar_clouds import current
    try:
        now = utcnow()
        data = prepared_hourly_snapshot("metar-clouds")
        if data is None:
            data = local_hourly_metars(now)
        elif data.get("version") not in (2, 3):
            return jsonify(error="Hourly METAR history is being prepared. Please refresh shortly."), 503, {"Cache-Control": "no-store"}
        result = current(data, now)
        response = jsonify(result)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "Accept-Encoding"
        if request.accept_encodings["gzip"] > 0 and len(response.data) >= 10_000:
            response.set_data(gzip.compress(response.data, compresslevel=3))
            response.headers["Content-Encoding"] = "gzip"
        return response
    except Exception:
        app.logger.exception("METAR cloud reports unavailable")
        return jsonify(error="METAR cloud reports are unavailable. Please refresh shortly."), 502


@app.get("/healthz")
def health():
    return jsonify(status="ok")


@app.get("/api/radar")
def radar_api():
    try:
        now = utcnow()
        site = request.args.get("site", "KMPX")
        if site not in RADAR_SITES:
            return jsonify(error="Unknown radar site."), 400
        product = request.args.get("product", "base")
        if product != "base":
            return jsonify(error="Unknown radar product."), 400
        data = prepared_snapshot(f"radar-{site}", 180)
        if not data or data.get("renderVersion") != NATIVE_VERSION:
            return jsonify(error="Native radar is being prepared. Please refresh shortly."), 503
        scans = [frame for frame in data["frames"]
                 if now - timedelta(hours=2) <= datetime.fromisoformat(frame["time"].replace("Z", "+00:00")) <= now]
        if not scans:
            return jsonify(error=f"No recent {site} scans are available."), 503
        return jsonify({**data, "frames": scans, "windowStart": iso(now-timedelta(hours=2)), "windowEnd": iso(now)})
    except Exception:
        app.logger.exception("Radar scan list failed")
        return jsonify(error="Radar feed unavailable. Please try again shortly."), 502


# Keep model estimates separate from the observed AirNow snapshot.
_aqi_lock = threading.Lock()
_aqi_series = {}
_aqi_retry = 0


@app.get("/api/aqi-forecast")
def hopkins_air_forecast():
    global _aqi_series, _aqi_retry
    first = int(utcnow().timestamp()) // 3600 * 3600 + 3600
    with _aqi_lock:
        if time.monotonic() >= _aqi_retry:
            _aqi_retry = time.monotonic() + 600
            try:
                url = ("https://air-quality-api.open-meteo.com/v1/air-quality?"
                       "latitude=44.925&longitude=-93.404&hourly=us_aqi&forecast_days=3&timeformat=unixtime")
                with urlopen(Request(url, headers={"User-Agent": "WeatherLab-Hopkins/1.0"}), timeout=6) as response:
                    hourly = json.loads(response.read(100000))["hourly"]
                series = {t: round(v) for t, v in zip(hourly["time"], hourly["us_aqi"])
                          if type(t) is int and type(v) in (float, int) and 0 <= v <= 500}
                if all(first + i * 3600 in series for i in range(30)):
                    _aqi_series = series
                    _aqi_retry = time.monotonic() + 21600
            except (OSError, KeyError, TypeError, ValueError):
                app.logger.warning("Hopkins CAMS forecast unavailable")
        hours = [first + i * 3600 for i in range(24)]
        if not all(t in _aqi_series for t in hours):
            return jsonify(error="Forecast unavailable"), 503, {"Cache-Control": "no-store"}
        return jsonify(hours=hours, values=[_aqi_series[t] for t in hours]), 200, {"Cache-Control": "no-store"}


@app.get("/api/aqi")
def local_aqi():
    from air_quality import MAX_AGE
    try:
        data = prepared_snapshot("aqi", 3 * 3600)
        if data is None:
            raise ValueError("No prepared AQI")
        age = utcnow() - datetime.fromisoformat(data["observedAt"])
        data["stale"] = data["stale"] or not timedelta(0) <= age < MAX_AGE
        return jsonify(data), 200, {"Cache-Control": "no-store"}
    except ValueError:
        return jsonify(error="AQI unavailable"), 503, {"Cache-Control": "no-store"}
    except Exception:
        app.logger.exception("AQI read failed")
        return jsonify(error="AQI unavailable"), 502, {"Cache-Control": "no-store"}


@app.get("/api/radar/<scan_id>/metadata")
def radar_metadata(scan_id):
    try:
        data = prepared_snapshot("radar", 600)
        if data:
            frame = next((f for f in data["frames"] if f["id"] == scan_id), None)
            return jsonify(bounds=frame["bounds"]) if frame else (jsonify(error="Unknown prepared scan"), 404)
        if scan_id not in {s["id"] for s in get_scans()}:
            return jsonify(error="Scan is outside the current loop."), 404
        _, bounds = radar_frame(scan_id)
        return jsonify(bounds=bounds)
    except Exception:
        app.logger.exception("Radar frame failed")
        return jsonify(error="This radar scan could not be loaded."), 502


@app.get("/api/radar/<scan_id>.png")
def radar_png(scan_id):
    try:
        if get_store() is not None:
            return prepared_asset(f"radar/{RENDER_VERSION}/{scan_id}.png")
        # Cached frames remain valid even if the scan list has just advanced.
        if scan_id not in {s["id"] for s in get_scans()}:
            return jsonify(error="Scan is outside the current loop."), 404
        png, _ = radar_frame(scan_id)
        return Response(png, mimetype="image/png", headers={"Cache-Control": "public, max-age=3600"})
    except Exception:
        app.logger.exception("Radar frame failed")
        return jsonify(error="This radar scan could not be loaded."), 502


@lru_cache(maxsize=96)
def prepared_image(key):
    store = get_store()
    value = store.read(key) if store else None
    if value is None:
        # Exceptions are not retained by lru_cache. A missing frame must not
        # evict every successfully warmed file from the server cache.
        raise FileNotFoundError(key)
    return value


@app.get("/api/prepared/<path:key>")
def prepared_asset(key):
    # Public visitors may read only immutable image objects, never manifests or
    # arbitrary bucket files. Only the private collector can trigger processing.
    allowed = (re.fullmatch(r"radar/" + re.escape(NATIVE_VERSION) + r"/KMPX/\d{17}\.bin", key)
               or re.fullmatch(r"radar/" + re.escape(RENDER_VERSION) + r"/\d{12}\.png", key)
               or re.fullmatch(r"satellite/truecolor/\d{14}\.jpg", key)
               or re.fullmatch(r"satellite/maps/[a-f0-9]{24}\.png", key))
    if not allowed:
        return jsonify(error="Unknown image"), 404
    try:
        image = prepared_image(key)
        headers = {"Cache-Control": "public, max-age=86400, immutable"}
        if key.endswith(".bin"):
            headers["Content-Encoding"] = "gzip"
        return Response(image, mimetype="application/octet-stream" if key.endswith(".bin") else "image/jpeg" if key.endswith(".jpg") else "image/png",
                        headers=headers)
    except FileNotFoundError:
        return jsonify(error="Image not prepared yet"),404
    except Exception:
        app.logger.exception("Prepared image read failed")
        return jsonify(error="Prepared image temporarily unavailable"), 502


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), debug=False)
