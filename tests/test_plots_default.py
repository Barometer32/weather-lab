from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import app
import collector
import verify_weather_release as verify


def test_current_default_passes_release_layout_check():
    html = app.app.test_client().get('/').text
    with patch.object(verify, 'read', return_value=html):
        verify.check_layout('local')
    assert 'id="tab-current" aria-selected="true"' in html
    assert 'id="tab-metar"' not in html and 'id="tab-cont"' not in html
    assert 'id="tab-exp"' not in html
    assert 'id="tab-clouds"' in html and 'id="tab-observations"' not in html
    assert 'id="tab-nws"' not in html and 'id="tab-expmetar"' not in html
    assert 'id="tab-hourly"' not in html and 'id="tab-hrmetar"' not in html
    assert 'id="metar-history" hidden' not in html
    assert 'id="metar-notice"' not in html


def test_current_uses_only_complete_three_station_routine_averages():
    now = datetime(2026, 12, 8, 20, 4, tzinfo=timezone.utc)
    hour = now.replace(minute=0)
    history = []
    for offset in range(12):
        label = hour - timedelta(hours=offset)
        stamp = app.iso(label - timedelta(minutes=7))
        reports = [{"station": station, "reportType": "METAR", "time": stamp,
                    "temp": temp, "dewp": temp - 5, "wspd": speed, "wdir": direction}
                   for station, temp, speed, direction in (
                       ("KMSP", 0, 8, 350), ("KFCM", 5, 8, 10), ("KMIC", 10, 8, "VRB"),
                       ("KSTP", 20, 0, None))]
        if offset == 0:
            reports[2]["reportType"] = "SPECI"
        history.append({"hour": app.iso(label), "stations": reports})

    prepared = {"version": 3, "history": history, "stale": False}
    with patch("app.prepared_hourly_snapshot", return_value=prepared) as saved, \
            patch("app.utcnow", return_value=now), patch("app.download") as download:
        response = app.app.test_client().get("/api/current")
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    saved.assert_called_once_with("metar-clouds")
    download.assert_not_called()
    rows = response.json["history"]
    assert len(rows) == 13
    assert [row["hour"] for row in rows[:12]] == [frame["hour"] for frame in history]
    assert response.json["pending"] and response.json["nextCheckAt"] == app.iso(now + timedelta(minutes=2))
    assert rows[0] == {"hour": history[0]["hour"], "available": False,
                       "tempF": None, "dewpointF": None, "wind": None}
    assert rows[1]["available"] and rows[1]["tempF"] == 41 and rows[1]["dewpointF"] == 32
    wind = rows[1]["wind"]
    assert wind["speedMph"] == 9.206 and wind["speedCount"] == 3
    assert wind["directionCount"] == 2 and wind["direction"] % 360 == 0


def test_retired_routes_do_not_read_storage_or_download_anything():
    with patch('app.get_store') as store, patch('app.download') as source:
        client = app.app.test_client()
        for path in ('/static/exp-plots.js', '/static/contour-view.js', '/static/contour-model.js',
                     '/static/contour-worker.js', '/static/metar-grid-averages.js', '/api/metar-usa'):
            assert client.get(path).status_code == 404
        for path in ['/api/observations', '/static/observations.js', '/api/nws/places', '/api/nws/weather', '/static/nws-travel.js', '/api/expmetar', '/static/expmetar.js', '/api/hrmetar', '/api/hourly', '/api/lamp', '/static/lamp-hourly.js', '/static/hrmetar.js','/static/metar-plots.js','/static/avgmetar.js','/api/tempest','/static/tempest-views.js','/api/airport-observations','/static/airport-observations.js','/api/rapmet','/api/rapmetar','/static/rapmetar-views.js','/static/rapmet-views.js','/static/rapmet-stations.json','/api/conditions', '/static/conditions-views.js', '/static/conditions-model.js', '/api/rtmetar', '/api/mesonet', '/static/mesonet-views.js', '/api/observations/hourly', '/api/observations/current', '/api/observations/rtma', '/static/current-observations.js', '/static/rtma-observations.js']:
            assert client.get(path).status_code == 404
        store.assert_not_called()
        source.assert_not_called()
    with patch('collector.get_store') as store:
        client = collector.app.test_client()
        for path in ['/collect/current-hourly', '/collect/hrmetar','/collect/hourly','/collect/lamp','/collect/tempest','/collect/airport-observations','/collect/rapmet','/collect/rapmetar','/collect/hennepin-mesonet', '/collect/public-conditions', '/collect/rtmetar', '/collect/mesonet', '/collect/hourly-observations', '/collect/rapid-observations', '/collect/observation-stations', '/collect/rtma-observations']:
            assert client.post(path).status_code == 404
        store.assert_not_called()
