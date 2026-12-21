"""Verify prepared weather products and the Upper Midwest maps."""
import argparse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json
import re
import time
from urllib.request import urlopen
from urllib.error import HTTPError, URLError


def read_bytes(base, path):
    # Domain routing can briefly return 503 after a Cloud Run traffic change.
    # A single transient response must not roll back a healthy replacement.
    for attempt in range(3):
        try:
            with urlopen(base.rstrip("/") + path, timeout=25) as response:
                return response.read()
        except HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
        time.sleep(attempt + 1)


def read(base, path):
    return read_bytes(base, path).decode()


def check_layout(base):
    html = read(base, "/")
    assert 'id="tab-current" aria-selected="true" aria-controls="current">CURRENT</button>' in html
    assert '<section id="current" role="tabpanel" aria-labelledby="tab-current">' in html
    assert all(f'id="tab-{name}"' not in html and f'<section id="{name}"' not in html
               for name in ("metar", "cont", "exp"))
    assert 'id="tab-observations"' not in html and '<section id="observations"' not in html
    assert 'href="/api/station-plots?view=loop" as="fetch"' in html
    assert 'href="/api/current" as="fetch"' in html
    assert '/static/current-hourly.js?v=local-aqi-v1' in html
    current = html.split('<section id="current"', 1)[1].split('</section>', 1)[0]
    assert re.findall(r'<h1>([^<]+)</h1>', current) == ["KMSP · KFCM · KMIC"]
    assert re.findall(r'<th scope="col">([^<]+)</th>', current) == ["Time (CT)", "Temp.", "Dew point", "Wind"]
    assert current.index('id="current-aqi"') < html.index('id="current-sun-angle"') < html.index('id="refresh-current"')
    assert 'id="current-temp"' not in html
    assert 'airport-observations.js' not in html
    assert 'rtma-observations.js' not in html
    assert 'id="tab-conditions"' not in html and 'conditions-views.js' not in html
    assert 'current-observations.js' not in html and '/api/observations/' not in html
    assert '/static/metar-model.js?v=airport-barb-tips-v1' in html
    assert re.findall(r'<button role="tab" id="tab-([^\"]+)"', html) == ["current", "clouds", "radar", "satellite", "nbm"]
    assert 'id="metar-product"' not in html
    assert 'AIRPORT METARS · UPPER MIDWEST' in html
    assert 'rapmet' not in html.lower()
    assert 'rtmetar' not in html.lower()
    assert 'mesonet-views.js' not in html and 'id="mesonet-map"' not in html
    assert 'id="tab-mesonet"' not in html and '<section id="mesonet"' not in html
    assert '/static/avgmetar.js' not in html
    assert '/static/metar-plots.js' not in html
    assert '/static/metar-grid.js' not in html
    assert '/static/exp-plots.js' not in html
    assert all(asset not in html for asset in ("/static/metar-grid-averages.js", "/static/contour-view.js", "/api/metar-usa"))
    assert '/static/metar-views.js?v=cloud-freeze-v1' in html
    assert '/static/observations.js' not in html
    assert 'air-quality-views' not in html and 'air-quality-map' not in html
    assert '/static/prepared-data.js?v=local-aqi-v1' in html
    assert '/static/sun-angle.js?v=forecast-clock-v2' in html
    assert 'id="metar-notice"' not in html
    assert 'id="sun-angle"' in html
    assert 'id="satellite-product"' not in html and '<h1>True Color</h1>' in html
    assert '/static/app.js?v=nbm-even-v1' in html
    assert 'id="satellite-save-view"' in html and 'id="satellite-reset"' in html
    assert 'id="radar-product"' not in html and "KMPX · LOWEST TILT" in html
    assert '/static/style.css?v=local-aqi-v1' in html
    assert 'id="forecast"' not in html and 'id="forecast-periods"' not in html
    assert '<section id="clouds" role="tabpanel" aria-labelledby="tab-clouds" hidden>' in html
    assert all('id="tab-' + tab + '"' not in html for tab in ("hourly", "hrmetar"))
    assert 'id="tab-expmetar"' not in html
    assert 'id="tab-nws"' not in html and 'id="nbm-periods"' in html
    assert "nws-travel.js" not in html and "lamp-hourly.js" not in html
    assert 'id="forecast-hourly"' not in html and 'forecast-switch' not in html
    assert 'tempest' not in html.lower()
    print("Verified CURRENT opens first and radar shows only the lowest tilt.")


def check_hourly(base, *, complete_current=False):
    current = json.loads(read(base, "/api/current"))
    history = current["history"]
    assert len(history) == 13 and current["prepared"] and not current.get("stale")
    hours = [datetime.fromisoformat(row["hour"].replace("Z", "+00:00")) for row in history]
    assert all((a - b).total_seconds() == 3600 for a, b in zip(hours, hours[1:]))
    assert history[0]["available"], "CURRENT must open with the latest complete Twin Cities average"
    for row in history:
        assert all((row[key] is not None) == row["available"] for key in ("tempF", "dewpointF", "wind"))
    available = sum(row["available"] for row in history)
    if complete_current:
        assert available == len(history), f"CURRENT backfill has {available}/{len(history)} hours"
    print(f"Verified CURRENT has the latest complete Twin Cities average and {available}/13 populated hours.")

    data = json.loads(read(base, "/api/station-plots?view=loop"))
    assert data.get("loopVersion") == "prepared-hourly-loop-v1"
    frozen = data.get("sourcePolicy") == "airport-40-through-59-freeze-02"
    assert frozen or data.get("sourcePolicy") == "airport-prefer-53-50-through-00-fallback-05"
    assert not data.get("historyPending") and not data.get("stale")
    frames = data["history"]
    assert len(frames) == 4 and all(frame["stations"] for frame in frames)
    hours = [datetime.fromisoformat(frame["hour"].replace("Z", "+00:00")) for frame in frames]
    assert all((b - a).total_seconds() == 3600 for a, b in zip(hours, hours[1:]))
    for frame in frames:
        hour = datetime.fromisoformat(frame["hour"].replace("Z", "+00:00"))
        stations = frame["stations"]
        assert len({station["station"] for station in stations}) == len(stations)
        assert any(station.get("tempF") is not None for station in stations)
        for station in stations:
            assert station["station"] not in ("METRO", "AVG-METRO") and station["reportType"] in ("METAR", "SPECI")
            stamp = datetime.fromisoformat(station["time"].replace("Z", "+00:00"))
            if frozen:
                assert hour - timedelta(minutes=20) <= stamp < hour
            else:
                assert hour - timedelta(minutes=10) <= stamp <= hour
    assert any(s.get("layers") for frame in frames for s in frame["stations"]), "No CLOUDS reports are ready"
    print("Verified CLOUDS: four consecutive hours with independent airport reports.")


def check_removed(base):
    for path in ("/api/metar-usa", "/static/contour-model.js", "/static/contour-view.js", "/static/contour-worker.js", "/static/metar-grid-averages.js",
                 "/api/observations", "/static/observations.js", "/static/metar-plots.js", "/static/avgmetar.js", "/api/tempest", "/static/tempest-views.js", "/api/airport-observations", "/static/airport-observations.js", "/api/rapmet", "/static/rapmet-views.js", "/static/rapmet-stations.json", "/api/satellite/02", "/api/prepared/satellite/02/20261114230000.jpg", "/api/conditions", "/static/conditions-model.js", "/static/conditions-views.js", "/api/rtmetar", "/api/mesonet", "/static/mesonet-views.js", "/api/observations/current", "/api/observations/rtma", "/static/current-observations.js", "/static/rtma-observations.js",
                 "/api/rapmetar", "/static/rapmetar-views.js", "/api/hourly", "/api/hrmetar", "/static/hrmetar.js", "/api/expmetar", "/static/expmetar.js",
                 "/api/air-quality", "/static/air-quality-views.js", "/api/forecast", "/api/nws/places", "/api/nws/weather", "/static/nws-travel.js",
                 "/static/nbm.js", "/static/nbm-text.js", "/static/nbm-grid.js", "/static/metar-grid.js",
                 "/api/lamp", "/static/lamp-hourly.js", "/api/satellite/ntmicro", "/api/satellite/dcphase", "/api/prepared/satellite/dcphase/20261209181100.jpg"):
        try:
            read(base, path)
        except HTTPError as error:
            assert error.code == 404
        else:
            raise AssertionError(f"Retired endpoint still exists: {path}")
    print("Verified retired pages and endpoints are removed.")


def check_products(base, radar_only=False):
    """Verify every retained tab reads fresh prepared data and saved imagery."""
    products = [("RADAR", "/api/radar?site=KMPX", "frames"),
                ("SATELLITE True Color", "/api/satellite/truecolor", "frames"),
                ("NBM Hopkins", "/api/nbm", "periods"),
                ("CURRENT AQI", "/api/aqi", "observedAt")]
    for name, path, items in products:
        if radar_only and not path.startswith("/api/radar?"):
            continue
        data = json.loads(read(base, path))
        assert data.get("checkedAt") and data.get("stale") is False, f"{name}: background data is stale"
        assert data.get(items), f"{name}: no prepared {items}"
        if path.startswith("/api/radar?"):
            assert data["elevationDegrees"] in (0.3, 0.5)
            assert all(frame["elevationDegrees"] == data["elevationDegrees"] for frame in data["frames"])
        if path.startswith("/api/satellite/"):
            assert [product["id"] for product in data["products"]] == ["truecolor"]
        if path == "/api/satellite/truecolor":
            assert data.get("product") == data.get("defaultProduct") == "truecolor" and len(data["frames"]) == 24, "Default True Color loop is still preparing"
        if path == "/api/nbm":
            assert data["point"] == {"name":"Hopkins, MN","latitude":44.9244,"longitude":-93.414}
            run = datetime.fromisoformat(data["initializedAt"].replace("Z", "+00:00"))
            local = run.astimezone(ZoneInfo("America/Chicago"))
            assert local.hour % 2 == 0 and local.minute == 0, "Expected an even-hour Hopkins NBM run"
            assert data["staleAt"] and len(data["periods"]) == 14
            print(f"Verified NBM initialization: {local:%Y-%m-%d %H:%M %Z}.")
            assert sum(p["isDaytime"] for p in data["periods"]) == 7
            for period in data["periods"]:
                detail = period["detailedForecast"]
                assert not re.search(r"\b(ceiling|layer|mid-level|low clouds|high clouds|ft)\b", detail, re.I)
                assert all(int(chance) % 10 == 0 for chance in re.findall(r"(\d+)%", detail))
            assert all(p["detailedForecast"] and isinstance(p["temperature"], int) for p in data["periods"])
        if path == "/api/aqi":
            assert data["area"] == "Twin Cities" and type(data["aqi"]) is int and data["aqi"] >= 0
            assert data["pollutant"] and data["category"] and "frames" not in data
            print(f"Verified {name}: {data['aqi']} observed {data['observedAt']}.")
            continue
        if items == "frames":
            asset = data[items][-1]["url"]
            assert asset.startswith("/api/prepared/"), f"{name}: asset is not prepared"
            assert read_bytes(base, asset), f"{name}: prepared asset is empty"
        print(f"Verified {name}: {len(data[items])} prepared {items}, checked {data['checkedAt']}.")
        if data.get("sourceDelayed"):
            print(f"{name}: upstream source is delayed; the original observation time is preserved.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--layout-only", action="store_true")
    parser.add_argument("--all-products", action="store_true")
    parser.add_argument("--radar-only", action="store_true")
    parser.add_argument("--complete-current", action="store_true", help="Require all 13 CURRENT hours to be populated")
    args = parser.parse_args()
    check_layout(args.url)
    if args.radar_only:
        check_products(args.url, radar_only=True)
        check_hourly(args.url, complete_current=args.complete_current)
    elif not args.layout_only:
        check_hourly(args.url, complete_current=args.complete_current)
        check_removed(args.url)
        if args.all_products:
            check_products(args.url)
