from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import pytest

import app
from extend_satellite_lifecycle import extend
from satellite import BASE, DEFAULT_PRODUCT, PRODUCTS, page_url, parse_loop
from test_realtime import MemoryStore

NOW = datetime(2026, 11, 11, 19, 45, tzinfo=timezone.utc)


def test_true_color_source_keeps_latest_24_and_ignores_visible_red_images():
    prefix = BASE + '/truecolor/S_Minnesota.truecolor.'
    images = [prefix + (NOW-timedelta(minutes=i*5+4)).strftime('%Y%m%d.%H%M%S') + '.jpg' for i in range(48)]
    html = ' '.join(images) + ' ' + BASE + '/02/S_Minnesota.02.20261111.194100.jpg'
    data = parse_loop(html, 'truecolor', NOW)
    assert len(data['frames']) == 24
    assert data['product'] == data['defaultProduct'] == DEFAULT_PRODUCT == 'truecolor'
    assert [p['id'] for p in data['products']] == list(PRODUCTS)
    assert all('/truecolor/S_Minnesota.truecolor.' in f['url'] for f in data['frames'])
    assert 'local-S_Minnesota-truecolor-' in page_url('truecolor')
    assert 'Requires sunlight' in data['description']


def test_satellite_reads_prepared_data_for_only_the_supported_products():
    store = MemoryStore()
    retained = ['truecolor']
    retired = {'ntmicro': 'NT Microphysics', '02': 'Visible (red)', 'dcphase': 'Day Cloud Phase'}
    for product in retained:
        saved = parse_loop(f'{BASE}/{product}/S_Minnesota.{product}.20261111.194100.jpg', product, NOW)
        saved['products'].extend({'id': key, 'label': label} for key, label in retired.items())
        key = f'satellite/{product}/20261111194100.jpg'
        saved['frames'][0]['url'] = '/api/prepared/' + key
        saved.update(checkedAt=NOW.isoformat(), defaultProduct='02')
        store.write_json(f'live/satellite-{product}.json', saved)
        store.write(key, b'prepared satellite frame', 'image/jpeg')
    for product in retired:
        store.write(f'satellite/{product}/20261111194100.jpg', b'retired satellite frame', 'image/jpeg')
    app._cache.clear()
    app.prepared_image.cache_clear()
    with patch('app.get_store', return_value=store), patch('app.utcnow', return_value=NOW), patch('app.download') as upstream:
        client = app.app.test_client()
        for product in retained:
            response = client.get(f'/api/satellite/{product}')
            assert response.status_code == 200
            assert response.json['product'] == product
            assert response.json['defaultProduct'] == 'truecolor'
            assert [item['id'] for item in response.json['products']] == retained
            assert client.get(response.json['frames'][0]['url']).data == b'prepared satellite frame'
        for product in retired:
            assert client.get(f'/api/satellite/{product}').status_code == 404
            assert client.get(f'/api/prepared/satellite/{product}/20261111194100.jpg').status_code == 404
    upstream.assert_not_called()


def test_visible_lifecycle_extension_preserves_custom_rules_and_is_idempotent():
    metadata = {'name':'weather-data', 'lifecycle': {'rule':[
        {'action':{'type':'SetStorageClass','storageClass':'COLDLINE'}, 'condition':{'age':365,'matchesPrefix':['custom/']}},
        {'action':{'type':'Delete'},'condition':{'age':1,'matchesPrefix':['radar/','satellite/truecolor/']}}
    ]}}
    original = deepcopy(metadata)
    result = extend(metadata, 'weather-data')
    assert metadata == original
    assert result['rule'][:-1] == metadata['lifecycle']['rule']
    assert result['rule'][-1]['condition'] == {'age':1,'matchesPrefix':['satellite/02/']}
    assert extend({'name':'weather-data','lifecycle':result}, 'weather-data') == result
    assert len(extend({'name':'weather-data'}, 'weather-data')['rule']) == 1


def test_lifecycle_extension_rejects_wrong_bucket_and_unrecognized_policy():
    with pytest.raises(ValueError, match='Unexpected data bucket'):
        extend({'name':'unrelated-data'}, 'weather-data')
    with pytest.raises(ValueError, match='Unexpected bucket lifecycle'):
        extend({'name':'weather-data','lifecycle':{'rule':'unrecognized'}}, 'weather-data')


def test_minute_tick_adds_only_latest_and_preserves_loop():
    from io import BytesIO
    from PIL import Image
    import collector
    store = MemoryStore()
    key = "live/satellite-truecolor.json"
    prefix = BASE + "/truecolor/S_Minnesota.truecolor."
    urls = [prefix + (NOW-timedelta(minutes=i*5+4)).strftime("%Y%m%d.%H%M%S") + ".jpg" for i in range(26)]
    old = parse_loop(" ".join(urls[2:]), "truecolor", NOW)
    old.update(checkedAt=NOW.isoformat(), boundarySources={"map": "/api/prepared/map"})
    store.write_json(key, old)
    buf = BytesIO()
    Image.new("RGB", (1600, 900)).save(buf, "JPEG")
    now = NOW + timedelta(minutes=1)
    html = " ".join(urls).encode()
    with patch("collector.check_forecast"), patch("collector.collect_radar_site", return_value={"frames": 30}) as radar, \
            patch("app.download", side_effect=[html, buf.getvalue(), html]) as download:
        assert collector.collect_minute(store, NOW) == {"frames": 30}
        download.assert_not_called()
        assert collector.collect_minute(store, now) == {"frames": 30}
        updated = store.read_json(key)
        assert len(updated["frames"]) == 24
        assert updated["frames"][-1]["url"].endswith("20261111194100.jpg")
        assert updated["boundaries"] == ["/api/prepared/map"]
        assert updated["unavailableImages"] == 1
        store.writes.clear()
        collector.collect_minute(store, now + timedelta(minutes=1))
        assert store.writes == []
        assert [c.args[0] for c in download.call_args_list] == [page_url("truecolor"), urls[0], page_url("truecolor")]
        assert radar.call_count == 3


def test_quick_check_failure_does_not_fail_radar_or_overwrite_satellite():
    import collector
    store = MemoryStore()
    with patch("collector.check_forecast"), patch("collector.collect_radar_site", return_value={"frames": 22}), patch("app.download", side_effect=TimeoutError):
        assert collector.collect_minute(store, NOW+timedelta(minutes=2)) == {"frames": 22}
    assert not store.writes and not collector.locks["satellite"].locked()


def test_slower_backfill_keeps_newer_publication():
    import collector
    store = MemoryStore()
    key = "live/satellite-truecolor.json"
    prefix = BASE + "/truecolor/S_Minnesota.truecolor."
    old = prefix + "20261111.193600.jpg"
    newest = parse_loop(prefix+"20261111.194100.jpg", "truecolor", NOW)
    newest["checkedAt"] = (NOW+timedelta(minutes=1)).isoformat()
    store.write_json(key, newest)
    with patch("app.download", side_effect=[old.encode(), b"bad image"]):
        collector.collect_product(store, "truecolor", NOW)
    result = store.read_json(key)
    assert result["frames"] == newest["frames"]
    assert result["checkedAt"] == newest["checkedAt"]
