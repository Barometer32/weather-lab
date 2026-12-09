"""Verify prepared weather products and the Upper Midwest maps."""
import argparse
from datetime import datetime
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
    assert 'id="tab-metar" aria-selected="false" aria-controls="metar" tabindex="-1">METAR</button>' in html
    assert '<section id="metar" role="tabpanel" aria-labelledby="tab-metar" hidden>' in html
    assert 'id="tab-exp"' not in html and '<section id="exp"' not in html
    assert 'id="metar-plots-map" data-station-model="combined-v1"' in html
    assert 'id="tab-observations"' not in html and '<section id="observations"' not in html
    assert 'href="/api/station-plots?view=loop" as="fetch"' in html
    assert 'href="/api/current" as="fetch"' in html
    assert '/static/current-hourly.js?v=hourly-average-v4' in html
    current = html.split('<section id="current"', 1)[1].split('</section>', 1)[0]
    assert re.findall(r'<th scope="col">([^<]+)</th>', current) == ["Time (CT)", "Temp.", "Dew point", "Wind"]
    assert html.index('id="current-sun-angle"') < html.index('id="refresh-current"')
    assert 'id="current-temp"' not in html
    assert 'airport-observations.js' not in html
    assert 'rtma-observations.js' not in html
    assert 'id="tab-conditions"' not in html and 'conditions-views.js' not in html
    assert 'current-observations.js' not in html and '/api/observations/' not in html
    assert '/static/metar-model.js?v=usa-v1' in html
    assert re.findall(r'<button role="tab" id="tab-([^\"]+)"', html) == ["current", "metar", "cont", "clouds", "radar", "satellite", "forecast", "air-quality"]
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
    assert '/static/metar-grid-averages.js?v=usa-v1' in html
    assert '/static/metar-views.js?v=usa-v1' in html
    assert '<section id="cont" role="tabpanel" aria-labelledby="tab-cont" hidden>' in html
    assert '/static/contour-view.js?v=usa-v1' in html
    assert all(f'id="cont-{field}"' in html for field in ("temperature", "dewpoint", "wind", "pressure", "region", "qc"))
    assert '45-MILE GRID · HOURLY THREE-AIRPORT AVERAGES' in html
    assert '/static/observations.js' not in html
    assert '/static/air-quality-views.js?v=airq-source-hours-v3' in html
    assert '/static/prepared-data.js?v=usa-v1' in html
    assert '/static/sun-angle.js?v=current-metar-v2' in html
    assert 'id="metar-notice"' not in html
    assert 'id="sun-angle"' in html and 'id="metar-plots-sun-angle"' in html
    options = html.split('id="satellite-product"', 1)[1].split('</select>', 1)[0]
    assert re.findall(r'<option value="([^\"]+)"', options) == ["truecolor", "dcphase", "ntmicro"]
    assert '<option value="truecolor" selected>True Color</option>' in options
    assert '/static/app.js?v=cont-v1' in html
    assert 'id="satellite-save-view"' in html and 'id="satellite-reset"' in html
    radar_menu = html.split('id="radar-product"', 1)[1].split("</select>", 1)[0]
    assert re.findall(r'<option value="([^"]+)"', radar_menu) == ["base", "composite"]
    assert '<option value="base" selected>Lowest tilt (0.5°)</option>' in radar_menu
    assert '<option value="composite">Composite</option>' in radar_menu
    assert '/static/style.css?v=usa-v1' in html
    assert 'id="forecast-periods"' in html
    assert '<section id="clouds" role="tabpanel" aria-labelledby="tab-clouds" hidden>' in html
    assert all('id="tab-' + tab + '"' not in html for tab in ("hourly", "hrmetar"))
    assert 'id="tab-expmetar"' not in html
    assert 'id="tab-nws"' not in html and 'id="tab-nbm"' not in html
    assert "nws-travel.js" not in html and "lamp-hourly.js" not in html
    assert 'id="forecast-hourly"' not in html and 'forecast-switch' not in html
    assert 'tempest' not in html.lower()
    print("Verified CURRENT opens first, METAR is the next tab, and radar offers Lowest tilt (0.5°) and Composite.")


def check_hourly(base):
    current = json.loads(read(base, "/api/current"))
    history = current["history"]
    assert len(history) == 13 and current["prepared"] and not current.get("stale")
    hours = [datetime.fromisoformat(row["hour"].replace("Z", "+00:00")) for row in history]
    assert all((a - b).total_seconds() == 3600 for a, b in zip(hours, hours[1:]))
    assert any(row["available"] for row in history[:2]), "No recent complete Twin Cities average"
    for row in history:
        assert all((row[key] is not None) == row["available"] for key in ("tempF", "dewpointF", "wind"))
    print("Verified CURRENT has a recent Twin Cities average and 13 hourly slots.")

    national = json.loads(read(base, "/api/metar-usa"))
    assert national["coverage"] == "united-states" and not national["stale"]
    assert len(national["history"]) == 4
    assert set(national["regions"]) == {"lower48", "alaska", "hawaii"}
    for frame in national["history"]:
        reports = frame["stations"]
        assert {report["region"] for report in reports} == set(national["regions"])
        assert len(reports) > 1000 and sum(report["slpHpa"] is not None for report in reports) > 100
    print("Verified four hours of national METARs and reported sea-level pressure.")


    data = json.loads(read(base, "/api/station-plots?view=loop"))
    assert data.get("loopVersion") == "prepared-hourly-loop-v1"
    assert not data.get("historyPending") and not data.get("stale")
    frames = data["history"]
    assert len(frames) == 4 and all(frame["stations"] for frame in frames)
    hours = [datetime.fromisoformat(frame["hour"].replace("Z", "+00:00")) for frame in frames]
    assert all((b - a).total_seconds() == 3600 for a, b in zip(hours, hours[1:]))
    for frame in frames:
        stations = frame["stations"]
        assert len({station["station"] for station in stations}) == len(stations)
        assert any(station.get("tempF") is not None for station in stations)
        for station in stations:
            assert station["station"] not in ("METRO", "AVG-METRO") and station["reportType"] == "METAR"
            stamp = datetime.fromisoformat(station["time"].replace("Z", "+00:00"))
            assert 45 <= stamp.minute <= 59
    assert any(s.get("layers") for frame in frames for s in frame["stations"]), "No CLOUDS reports are ready"
    print("Verified METAR and CLOUDS: four consecutive hours with independent airport reports.")


def check_removed(base):
    for path in ("/api/observations", "/static/observations.js", "/static/metar-plots.js", "/static/avgmetar.js", "/api/tempest", "/static/tempest-views.js", "/api/airport-observations", "/static/airport-observations.js", "/api/rapmet", "/static/rapmet-views.js", "/static/rapmet-stations.json", "/api/satellite/02", "/api/prepared/satellite/02/20261114230000.jpg", "/api/conditions", "/static/conditions-model.js", "/static/conditions-views.js", "/api/rtmetar", "/api/mesonet", "/static/mesonet-views.js", "/api/observations/current", "/api/observations/rtma", "/static/current-observations.js", "/static/rtma-observations.js",
                 "/api/rapmetar", "/static/rapmetar-views.js", "/api/hourly", "/api/hrmetar", "/static/lamp-hourly.js", "/static/hrmetar.js", "/api/expmetar", "/static/expmetar.js",
                 "/api/nws/places", "/api/nws/weather", "/static/nws-travel.js",
                 "/api/nbm", "/static/nbm.js", "/static/nbm-text.js", "/static/nbm-grid.js", "/static/metar-grid.js"):
        try:
            read(base, path)
        except HTTPError as error:
            assert error.code == 404
        else:
            raise AssertionError(f"Retired endpoint still exists: {path}")
    print("Verified retired pages and endpoints, including NBM, are removed.")


def check_products(base, radar_only=False):
    """Verify every retained tab reads fresh prepared data and saved imagery."""
    products = [("RADAR", "/api/radar?site=KMPX", "frames"),
                ("RADAR Composite", "/api/radar?site=KMPX&product=composite", "frames"),
                ("SATELLITE True Color", "/api/satellite/truecolor", "frames"),
                ("SATELLITE dcphase", "/api/satellite/dcphase", "frames"),
                ("SATELLITE ntmicro", "/api/satellite/ntmicro", "frames"),
                ("FORECAST", "/api/forecast", "periods"),
                ("AIR Q", "/api/air-quality", "frames")]
    for name, path, items in products:
        if radar_only and not path.startswith("/api/radar?"):
            continue
        data = json.loads(read(base, path))
        assert data.get("checkedAt") and data.get("stale") is False, f"{name}: background data is stale"
        assert data.get(items), f"{name}: no prepared {items}"
        if path.endswith("product=composite"):
            assert all(frame["sweepCount"] >= 2 and len(frame["elevations"]) >= 2 for frame in data["frames"])
        if path == "/api/satellite/truecolor":
            assert data.get("product") == data.get("defaultProduct") == "truecolor" and len(data["frames"]) == 24, "Default True Color loop is still preparing"
        if path == "/api/forecast":
            assert "lamp" not in data and "hourly" not in data, "Expected the text forecast only"
        if path == "/api/air-quality":
            assert "pendingHour" not in data
            assert all(f["time"] == f["sourceTime"] and f.get("sourceProduct") != "airnow-combined-kml"
                       for f in data["frames"]), "Air Q loop must use published source-hour maps"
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
    args = parser.parse_args()
    check_layout(args.url)
    if args.radar_only:
        check_products(args.url, radar_only=True)
        check_hourly(args.url)
    elif not args.layout_only:
        check_hourly(args.url)
        check_removed(args.url)
        if args.all_products:
            check_products(args.url)
