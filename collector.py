"""Private scheduled HTTP collector; Cloud Run IAM authenticates requests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
import logging
import threading
import time

from flask import Flask, jsonify
from PIL import Image

import app as weather
from realtime import get_store
from satellite import PRODUCTS, FRAME_COUNT, page_url, parse_loop, latest_frames, frame_window

app = Flask(__name__)
locks = {name: threading.Lock() for name in ("radar-KMPX", "satellite", "metar-clouds", "air-quality")}


def collect_radar(store, now):
    return {"KMPX": collect_radar_site(store, now, "KMPX")}


def collect_radar_site(store, now, site):
    from native_radar import collect_site
    palette = [{"dbz": value, "color": color} for value, color in weather.PALETTE]
    return collect_site(store, now, site, palette, budget=45)


def check_latest_satellite(store, now):
    # The five-minute satellite job handles the entire loop and boundary changes.
    if not locks["satellite"].acquire(blocking=False):
        return
    try:
        collect_product(store, "truecolor", now, latest_only=True)
    except Exception:
        app.logger.exception("True Color check failed, retaining prepared images")
    finally:
        locks["satellite"].release()


forecast_lock = threading.Lock()


def check_forecast(store, now):
    # Use the existing minute job for startup and missed quarter-hours.
    # Only the first successful check in a quarter needs to fetch from NWS.
    if not forecast_lock.acquire(blocking=False):
        return
    try:
        from nws_forecast import FORECAST_VERSION, timestamp
        slot = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
        previous = store.read_json("live/forecast.json") or {}
        if (previous.get("forecastVersion") == FORECAST_VERSION and previous.get("checkedAt")
                and timestamp(previous["checkedAt"]) >= slot):
            return
        failure = store.read_json("live/forecast-failure.json")
        if failure and timestamp(failure["attemptedAt"]) >= max(slot, now - timedelta(minutes=2)):
            return
        collect_forecast(store, now)
    except Exception:
        app.logger.exception("NWS check failed, retaining previous forecast")
    finally:
        forecast_lock.release()


def collect_minute(store, now):
    # Existing minute tick. Independent tasks publish as soon as each is ready.
    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(check_forecast, store, now)
        if now.minute % 5:
            pool.submit(check_latest_satellite, store, now)
        return collect_radar_site(store, now, "KMPX")


def collect_product(store, product, now, *, latest_only=False):
    # Keep an older source pool so a missing/corrupt image can be replaced by
    # the next real available image, including during a cold backfill.
    options = {"timeout": 6} if latest_only else {}
    data = parse_loop(weather.download(page_url(product), **options).decode(), product, now, frame_limit=FRAME_COUNT*2)
    manifest_key = f"live/satellite-{product}.json"
    previous = store.read_json(manifest_key) or {}
    old = {f["time"]: f for f in latest_frames(previous.get("frames", []),now)}
    old_boundaries = previous.get("boundarySources", {})
    if latest_only:
        if not old or data["frames"][-1]["time"] <= max(old):
            return
        # Reuse the known map while the regular job checks for boundary updates.
        data["boundaries"] = list(old_boundaries)
    boundaries = []
    for url in data["boundaries"]:
        if url in old_boundaries:
            boundaries.append(old_boundaries[url])
            continue
        image = weather.download(url)
        with Image.open(BytesIO(image)) as opened:
            if opened.size != (data["width"], data["height"]):
                raise ValueError("Satellite boundary grid changed")
            opened.verify()
        key = f"satellite/maps/{sha256(url.encode()).hexdigest()[:24]}.png"
        store.write(key, image, "image/png")
        boundaries.append(f"/api/prepared/{key}")
    source_boundaries = data["boundaries"]
    source_frames = data["frames"]
    target_frames=source_frames[-FRAME_COUNT:]
    frames=dict(old)
    deadline = time.monotonic() + 150
    added = 0
    published = None

    def publish():
        def merge(current):
            current = current or {}
            # A backfill can overlap a faster check on another instance.
            last = datetime.fromisoformat(current["checkedAt"].replace("Z", "+00:00")) if current else now
            newer = last > now
            stamp = max(now, last)
            selected = latest_frames([*frames.values(), *current.get("frames", [])], stamp)
            prepared = dict(current) if newer else {
                **data, "boundaries": boundaries, "boundarySources": dict(zip(source_boundaries, boundaries)),
                "checkedAt": weather.iso(now),
            }
            available = {frame["time"] for frame in selected}
            prepared.update(frame_window(selected, stamp), frames=selected)
            if not newer:
                prepared["unavailableImages"] = sum(f["time"] not in available for f in target_frames)
            return prepared
        store.update_json(manifest_key, merge)

    for frame in reversed(source_frames[-1:] if latest_only else source_frames):
        selected=latest_frames(frames.values(),now)
        if len(selected)==FRAME_COUNT and frame["time"]<selected[0]["time"]:break
        if frame["time"] in frames:
            continue
        if time.monotonic() >= deadline:
            break
        try:
            image = weather.download(frame["url"], **options)
            with Image.open(BytesIO(image)) as opened:
                if opened.size != (data["width"], data["height"]):
                    raise ValueError("Satellite image grid changed")
                opened.verify()
            stamp = datetime.fromisoformat(frame["time"].replace("Z", "+00:00")).strftime("%Y%m%d%H%M%S")
            key = f"satellite/{product}/{stamp}.jpg"
            store.write(key, image, "image/jpeg")
            frames[frame["time"]]={"time":frame["time"],"url":f"/api/prepared/{key}"}
            added += 1
        except Exception:
            app.logger.exception("Could not prepare satellite %s %s", product, frame["time"])
            continue
        if added == 1 or added % 4 == 0:
            publish()
            published = added
    if latest_only and not added:
        return
    if not frames:
        raise ValueError("No satellite frames prepared; previous manifest retained")
    if published != added:
        publish()
    selected=latest_frames(frames.values(),now)
    return {"frames":len(selected),"unavailable":sum(f["time"] not in {x["time"] for x in selected} for f in target_frames)}


def collect_satellite(store, now):
    results = {}
    with ThreadPoolExecutor(max_workers=len(PRODUCTS)) as pool:
        work = {product: pool.submit(collect_product, store, product, now) for product in PRODUCTS}
        for product, future in work.items():
            try:
                results[product] = future.result()
            except Exception:
                app.logger.exception("Satellite product failed: %s", product)
                results[product] = {"error": "Collection failed; previous images retained"}
    if all("error" in value for value in results.values()):
        raise ValueError("All satellite products failed")
    return results


def collect_metar_clouds(store, now):
    from metar_clouds import (CURRENT_HOURS, CURRENT_SNAPSHOT, FALLBACK_MINUTE, STATION_POLICY, SOURCE_POLICY, LOOP_KEY,
                              collect, prepare_current_history, prepared_loop, ready_plot_frames)
    previous = store.read_json("live/metar-clouds.json") or {}
    current_key = f"live/{CURRENT_SNAPSHOT}.json"

    def publish_current(source):
        if "currentHistory" in source:
            store.write_json(current_key, {key: source[key] for key in ("version", "checkedAt", "currentHistory")})

    target = weather.iso(now.replace(minute=0, second=0, microsecond=0))
    ready = (previous and previous.get("collectionMode") == "official-hourly-archive"
             and previous.get("sourcePolicy") == SOURCE_POLICY
             and previous.get("hourlyTarget") == target and previous.get("stations")
             and previous.get("stationPolicy") == STATION_POLICY
             and bool(ready_plot_frames(previous.get("history", [])[-4:])))
    if ready:
        # Keep the :05 fallback check distinct from the preceding :04 run.
        minute = (now.minute // 2) * 2
        if minute < FALLBACK_MINUTE <= now.minute:
            minute = FALLBACK_MINUTE
        slot = now.replace(minute=minute, second=0, microsecond=0)
        try:
            checked = datetime.fromisoformat(previous["checkedAt"].replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError):
            checked = None
        if checked is not None and checked >= slot:
            # Seed the fast public payload on rollout without re-downloading
            # an already complete observation window.
            loop = prepared_loop(previous)
            saved_loop = store.read_json(LOOP_KEY)
            if loop and (not saved_loop or saved_loop.get("checkedAt") != loop["checkedAt"]
                         or saved_loop.get("loopVersion") != loop["loopVersion"]):
                store.write_json(LOOP_KEY, loop)
            saved_current = store.read_json(current_key) or {}
            if saved_current.get("checkedAt") != previous["checkedAt"]:
                publish_current(previous)
            return {"stations": len(previous["stations"]), "status": "already prepared for this check"}
    data = collect(weather.download, now, previous)
    loop = prepared_loop(data)
    if loop:
        store.write_json(LOOP_KEY, loop)
    data["currentHistory"] = prepare_current_history(data, previous, now)
    last_backfill = previous.get("currentBackfillCheckedAt", "")
    if last_backfill:
        data["currentBackfillCheckedAt"] = last_backfill
    if (len(data["currentHistory"]) < CURRENT_HOURS and
            not weather.iso(now - timedelta(minutes=5)) < last_backfill <= weather.iso(now)):
        data["currentBackfillCheckedAt"] = weather.iso(now)
        try:
            data["currentHistory"] = prepare_current_history(data, previous, now, weather.get_reports())
        except (OSError, ValueError):
            app.logger.warning("Could not backfill prior Twin Cities hours from the METAR archive")
    store.write_json("live/metar-clouds.json", data)
    publish_current(data)
    # Incomplete collection never erases a previously usable prepared loop.
    return {"stations": len(data["stations"]), "routineReports": len(data["observationReports"]),
            "loopReady": loop is not None}


def collect_air_quality(store, now):
    from air_quality import collect
    previous = store.read_json("live/aqi.json") or {}
    if previous.get("checkedAt"):
        checked = datetime.fromisoformat(previous["checkedAt"].replace("Z", "+00:00"))
        if 0 <= (now - checked).total_seconds() < 29 * 60:
            return previous
    return collect(store, now)


def collect_forecast(store, now):
    from nws_forecast import current_periods, text_forecast_only, timestamp
    weather._cache.pop("nws-forecast", None)
    failures = {}
    try:
        data = weather.get_forecast(now, failures=failures)
    except Exception:
        if failures:
            store.write_json("live/forecast-failure.json", {"attemptedAt": weather.iso(now), "sources": failures})
        raise
    previous = store.read_json("live/forecast.json")
    if (previous and previous.get("forecastVersion") == data["forecastVersion"]
            and current_periods(previous["periods"], now)
            and timestamp(previous["updatedAt"]).replace(second=0, microsecond=0) >
            timestamp(data["updatedAt"]).replace(second=0, microsecond=0)):
        # NWS's two formats can briefly disagree. Keep the newer forecast.
        data = previous
    data = text_forecast_only(data, data["periods"])
    data["checkedAt"] = weather.iso(now)
    store.write_json("live/forecast.json", data)
    return {"periods": len(data["periods"]), "feed": data.get("forecastFeed")}


@app.get("/healthz")
def health():
    return jsonify(status="ok")


@app.post("/collect/<kind>")
def collect(kind):
    # A legacy Scheduler trigger may still be enabled. Acknowledge it
    # without reading the bucket or fetching any NWS data.
    if kind == "forecast":
        return "", 204
    jobs = {"radar-KMPX": collect_minute,
            "satellite": collect_satellite,
            "air-quality": collect_air_quality,
            "metar-clouds": collect_metar_clouds}
    if kind not in jobs:
        return jsonify(error="Unknown collection"), 404
    lock_kind = kind
    if not locks[lock_kind].acquire(blocking=False):
        return jsonify(status="already collecting"), 200
    try:
        store = get_store()
        if store is None:
            raise ValueError("WEATHER_DATA_BUCKET is required")
        return jsonify(status="prepared", result=jobs[kind](store, weather.utcnow()))
    except Exception:
        app.logger.exception("Background %s collection failed", kind)
        return jsonify(error="Collection failed; previous prepared data retained"), 502
    finally:
        locks[lock_kind].release()


logging.basicConfig(level=logging.INFO)
