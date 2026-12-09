from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import app
import collector
from lamp_hourly import SNAPSHOT_KEY, STATIONS, build_forecast, ceiling_kft, clouds, latest_cycle, view
from test_realtime import MemoryStore

CYCLE = datetime(2026, 11, 29, 14, 30, tzinfo=timezone.utc)
TOP = CYCLE + timedelta(minutes=30)


def bulletin(*, stations=STATIONS):
    length = 25
    blocks = []
    for index, station in enumerate(stations):
        values = {
            "UTC": [f"{(15 + offset) % 24:02d}" for offset in range(length)],
            "TMP": [-4 + index * 2] * length,
            "DPT": [-10 + index * 2] * length,
            "WDR": [(35, 1, 0)[index]] * length,
            "WSP": [10] * length,
            "CLD": ["OV"] * length,
            "CIG": [5 + index] * length,
            "P01": [10] * length,
        }
        values["P01"][2] = 70 + index * 10
        values["P01"][-1] = 90 + index * 5
        header = f" {station}   GFS LAMP GUIDANCE  11/29/2026  1430 UTC"
        lines = [" " + key + " " + "".join(f"{value:>3}" for value in row) for key, row in values.items()]
        blocks.append("\n".join([header, *lines]))
    return "\n\n".join(blocks)


def test_next_hour_and_precipitation_at_the_end_of_each_interval():
    forecast = build_forecast(bulletin(), CYCLE, TOP)
    rows = view(forecast, TOP)["rows"]
    assert len(rows) == 23
    first = dict(rows[0])
    assert (first.pop("windDirection") + 180) % 360 == pytest.approx(180)
    assert first == {
        "time": "2026-11-29T16:00:00Z", "endTime": "2026-11-29T17:00:00Z",
        "tempF": -2, "dewpointF": -8, "windMph": 12,
        "cloudCover": "Overcast", "ceilingKft": 6, "precipChance": 80,
    }
    assert rows[8]["time"] == "2026-11-30T00:00:00Z"
    assert rows[-1]["time"] == "2026-11-30T14:00:00Z"
    assert rows[-1]["endTime"] == "2026-11-30T15:00:00Z"
    assert rows[-1]["precipChance"] == 95


def test_next_hour_cycle_and_late_publication():
    assert latest_cycle(TOP - timedelta(seconds=1)) == CYCLE - timedelta(hours=1)
    assert latest_cycle(TOP) == CYCLE
    assert latest_cycle(TOP + timedelta(minutes=59)) == CYCLE
    forecast = build_forecast(bulletin(), CYCLE, TOP)
    delayed = view(forecast, TOP + timedelta(hours=1, minutes=5))
    assert delayed["stale"]
    assert len(delayed["rows"]) == 22
    assert delayed["rows"][0]["time"] == "2026-11-29T17:00:00Z"


def test_bulletin_requires_all_three_stations_from_the_same_cycle():
    with pytest.raises(ValueError, match="KMIC"):
        build_forecast(bulletin(stations=STATIONS[:2]), CYCLE, TOP)
    with pytest.raises(ValueError, match="cycle mismatch"):
        build_forecast(bulletin().replace("1430 UTC", "1330 UTC"), CYCLE, TOP)


def test_clouds_average_estimated_sky_coverage():
    assert clouds(["OV", "OV", "OV"]) == "Overcast"
    assert clouds(["OV", "BK", "FW"]) == "Broken"
    assert clouds(["CL", "SC", "FW"]) == "Few"


def test_ceiling_averages_bounded_ranges_and_handles_open_or_missing_values():
    assert ceiling_kft(["4", "6", "8"]) == 3
    assert ceiling_kft(["1", "2", "3"]) == "<1"
    assert ceiling_kft(["8", "8", "99"]) == ">12"
    assert ceiling_kft(["", "99", "X"]) is None


def test_scheduled_forecast_prepares_lamp_and_public_api_reads_the_snapshot():
    store = MemoryStore()
    previous = build_forecast(bulletin(), CYCLE, TOP)
    previous.pop('version')
    for row in previous['rows']:
        row.pop('ceilingKft')
    store.write_json(SNAPSHOT_KEY, previous)
    with patch('collector.get_store', return_value=store), \
         patch('app.get_store', return_value=store), \
         patch('app.utcnow', return_value=TOP), \
         patch('app.download', return_value=bulletin().encode('ascii')) as upstream, \
         patch('collector.collect_forecast', return_value={'periods': 14}):
        result = collector.app.test_client().post('/collect/forecast')
        assert result.json['result']['lamp']['cycle'] == '2026-11-29T14:30:00Z'
        assert store.read_json(SNAPSHOT_KEY)['rows'][-1]['precipChance'] == 95
        assert store.read_json(SNAPSHOT_KEY)['rows'][-1]['ceilingKft'] == 6
        assert collector.app.test_client().post('/collect/forecast').status_code == 200
        app._cache.clear()
        response = app.app.test_client().get('/api/lamp')
        assert response.status_code == 200
        assert len(response.json['rows']) == 23
        assert response.json['stations'] == list(STATIONS)
        upstream.assert_called_once()
    app._cache.clear()


def test_lamp_failure_keeps_the_last_run_and_text_forecast_updates():
    store = MemoryStore()
    previous = build_forecast(bulletin(), CYCLE, TOP)
    store.write_json(SNAPSHOT_KEY, previous)
    with patch('app.download', side_effect=OSError('Bulletin delayed')), \
         patch('collector.collect_forecast', return_value={'periods': 14}):
        result = collector.collect_forecasts(store, TOP + timedelta(hours=1))
    assert result['periods'] == 14 and 'error' in result['lamp']
    assert store.read_json(SNAPSHOT_KEY)['cycle'] == previous['cycle']
