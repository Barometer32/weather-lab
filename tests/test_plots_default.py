from unittest.mock import patch

import app
import collector
import verify_weather_release as verify


def test_metar_plots_default_passes_release_layout_check():
    html = app.app.test_client().get('/').text
    with patch.object(verify, 'read', return_value=html):
        verify.check_layout('local')
    assert 'id="tab-metar" aria-selected="true"' in html
    assert 'id="tab-exp"' not in html
    assert 'id="tab-clouds"' in html and 'id="tab-observations"' not in html
    assert 'id="tab-nws"' not in html and 'id="tab-expmetar"' not in html
    assert 'id="tab-hourly"' not in html and 'id="tab-hrmetar"' not in html
    assert 'id="metar-history" hidden' not in html
    assert 'id="metar-notice"' not in html


def test_retired_routes_do_not_read_storage_or_download_anything():
    with patch('app.get_store') as store, patch('app.download') as source:
        client = app.app.test_client()
        assert client.get('/static/exp-plots.js').status_code == 404
        for path in ['/api/current', '/api/observations', '/static/observations.js', '/api/nws/places', '/api/nws/weather', '/static/nws-travel.js', '/api/expmetar', '/static/expmetar.js', '/api/hrmetar', '/api/hourly', '/static/hrmetar.js', '/static/lamp-hourly.js','/static/metar-plots.js','/static/avgmetar.js','/api/tempest','/static/tempest-views.js','/api/airport-observations','/static/airport-observations.js','/api/rapmet','/api/rapmetar','/static/rapmetar-views.js','/static/rapmet-views.js','/static/rapmet-stations.json','/api/conditions', '/static/conditions-views.js', '/static/conditions-model.js', '/api/rtmetar', '/api/mesonet', '/static/mesonet-views.js', '/api/observations/hourly', '/api/observations/current', '/api/observations/rtma', '/static/current-observations.js', '/static/rtma-observations.js', '/static/current-hourly.js']:
            assert client.get(path).status_code == 404
        store.assert_not_called()
        source.assert_not_called()
    with patch('collector.get_store') as store:
        client = collector.app.test_client()
        for path in ['/collect/current-hourly', '/collect/hrmetar','/collect/hourly','/collect/tempest','/collect/airport-observations','/collect/rapmet','/collect/rapmetar','/collect/hennepin-mesonet', '/collect/public-conditions', '/collect/rtmetar', '/collect/mesonet', '/collect/hourly-observations', '/collect/rapid-observations', '/collect/observation-stations', '/collect/rtma-observations']:
            assert client.post(path).status_code == 404
        store.assert_not_called()
