"""Verify prepared weather products and the Upper Midwest maps."""
import argparse
from datetime import datetime, timedelta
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
    assert 'id="tab-metar" aria-selected="false" aria-controls="metar" tabindex="-1">METARS</button>' in html
    assert '<section id="metar" role="tabpanel" aria-labelledby="tab-metar" hidden>' in html
    assert 'id="metar-plots-map" data-station-model="combined-v1"' in html
    assert 'id="tab-observations"' not in html and '<section id="observations"' not in html
    assert 'href="/api/current" as="fetch"' in html
    assert '<section id="current" role="tabpanel" aria-labelledby="tab-current">' in html
    assert 'id="observations-history"' in html and '/static/current.js?v=twin-cities-current-v1' in html
    assert 'current-hourly.js' not in html
    assert 'airport-observations.js' not in html
    assert 'rtma-observations.js' not in html
    assert 'id="tab-conditions"' not in html and 'conditions-views.js' not in html
    assert 'current-observations.js' not in html and '/api/observations/' not in html
    assert '/static/metar-model.js?v=cloud-strict-spacing-v1' in html
    assert re.findall(r'<button role="tab" id="tab-([^\"]+)"', html) == ["current", "metar", "clouds", "radar", "satellite", "forecast", "air-quality"]
    assert 'id="metar-product"' not in html
    assert 'AIRPORT METARS · UPPER MIDWEST' in html
    assert 'rapmet' not in html.lower()
    assert 'rtmetar' not in html.lower()
    assert 'mesonet-views.js' not in html and 'id="mesonet-map"' not in html
    assert 'id="tab-mesonet"' not in html and '<section id="mesonet"' not in html
    assert '/static/avgmetar.js' not in html
    assert '/static/metar-plots.js' not in html
    assert '/static/metar-grid.js?v=twin-cities-current-v1' in html
    assert '/static/metar-views.js?v=twin-cities-current-v1' in html
    assert '/static/observations.js' not in html
    assert '/static/air-quality-views.js?v=airq-source-hours-v3' in html
    assert '/static/prepared-data.js?v=twin-cities-current-v1' in html
    assert '/static/sun-angle.js?v=twin-cities-current-v1' in html
    assert 'id="metar-notice"' not in html
    assert 'id="sun-angle"' in html and 'id="metar-plots-sun-angle"' in html
    options = html.split('id="satellite-product"', 1)[1].split('</select>', 1)[0]
    assert re.findall(r'<option value="([^\"]+)"', options) == ["truecolor", "dcphase", "ntmicro"]
    assert '<option value="truecolor" selected>True Color</option>' in options
    assert '/static/app.js?v=twin-cities-current-v1' in html
    assert '/static/style.css?v=twin-cities-current-v1' in html
    assert 'id="forecast-periods"' in html
    assert '<section id="clouds" role="tabpanel" aria-labelledby="tab-clouds" hidden>' in html
    assert all('id="tab-' + tab + '"' not in html for tab in ("hourly", "hrmetar"))
    assert 'id="tab-expmetar"' not in html
    assert 'id="tab-nws"' not in html and 'id="tab-nbm"' not in html
    assert "nws-travel.js" not in html and "lamp-hourly.js" not in html
    assert 'id="forecast-hourly"' not in html and 'forecast-switch' not in html
    assert 'tempest' not in html.lower()
    print("Verified CURRENT opens first, followed by METARS, with AIR Q last.")


def check_hourly(base):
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
    print("Verified METARS and CLOUDS: four consecutive hours with independent airport reports.")
    return data


def check_current(base, loop):
    data = json.loads(read(base, "/api/current"))
    history = data["history"]
    hours = [datetime.fromisoformat(frame["hour"]) for frame in history]
    assert len(hours) == 12 and all(b - a == timedelta(hours=1) for a, b in zip(hours, hours[1:]))
    metro = {"KMSP", "KMIC", "KFCM"}
    assert all({station["station"] for station in frame["stations"]} <= metro for frame in history)
    if data["checkedAt"] == loop["checkedAt"]:
        assert hours[-1] == datetime.fromisoformat(loop["history"][-1]["hour"])
        for current_frame, map_frame in zip(history[-4:], loop["history"]):
            expected = {station["station"]: station for station in map_frame["stations"] if station["station"] in metro}
            assert {station["station"] for station in current_frame["stations"]} == expected.keys()
            for station in current_frame["stations"]:
                assert all(expected[station["station"]].get(field) == station.get(field)
                           for field in ("tempF", "dewpointF", "wind"))
    print("Verified 12 CURRENT hours with the same Twin Cities source reports as METARS.")


def check_removed(base):
    for path in ( "/api/observations", "/static/observations.js", "/static/metar-plots.js", "/static/avgmetar.js", "/api/tempest", "/static/tempest-views.js", "/api/airport-observations", "/static/airport-observations.js", "/api/rapmet", "/static/rapmet-views.js", "/static/rapmet-stations.json", "/api/satellite/02", "/api/prepared/satellite/02/20261114230000.jpg", "/api/conditions", "/static/conditions-model.js", "/static/conditions-views.js", "/api/rtmetar", "/api/mesonet", "/static/mesonet-views.js", "/api/observations/current", "/api/observations/rtma", "/static/current-observations.js", "/static/rtma-observations.js",
                 "/api/rapmetar", "/static/rapmetar-views.js", "/api/hourly", "/api/hrmetar", "/static/lamp-hourly.js", "/static/hrmetar.js", "/api/expmetar", "/static/expmetar.js",
                 "/api/nws/places", "/api/nws/weather", "/static/nws-travel.js",
                 "/api/nbm", "/static/nbm.js", "/static/nbm-text.js", "/static/nbm-grid.js"):
        try:
            read(base, path)
        except HTTPError as error:
            assert error.code == 404
        else:
            raise AssertionError(f"Retired endpoint still exists: {path}")
    print("Verified retired pages and endpoints, including NBM, are removed.")


def check_products(base):
    """Verify every retained tab reads fresh prepared data and saved imagery."""
    products = [("RADAR", "/api/radar?site=KMPX", "frames"),
                ("SATELLITE True Color", "/api/satellite/truecolor", "frames"),
                ("SATELLITE dcphase", "/api/satellite/dcphase", "frames"),
                ("SATELLITE ntmicro", "/api/satellite/ntmicro", "frames"),
                ("FORECAST", "/api/forecast", "periods"),
                ("AIR Q", "/api/air-quality", "frames")]
    for name, path, items in products:
        data = json.loads(read(base, path))
        assert data.get("checkedAt") and data.get("stale") is False, f"{name}: background data is stale"
        assert data.get(items), f"{name}: no prepared {items}"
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
    args = parser.parse_args()
    check_layout(args.url)
    if not args.layout_only:
        check_current(args.url, check_hourly(args.url))
        check_removed(args.url)
        if args.all_products:
            check_products(args.url)
