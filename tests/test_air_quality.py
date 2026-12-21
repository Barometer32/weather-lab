from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import air_quality as aq
import app as weather
import collector
from test_realtime import MemoryStore

NOW = datetime(2026, 12, 21, 4, 13, tzinfo=timezone.utc)
ROW = b"12/20/26|12/20/26|22:00|CST|0|O|Y|Twin Cities|MN|44.9550|-93.1850|PM2.5|19|Good|No||MPCA\r\n"


def test_hourly_observation_filters_and_max():
    raw = (ROW + ROW.replace(b"19", b"43").replace(b"PM2.5", b"OZONE")
           + ROW.replace(b"19", b"77").replace(b"22:00", b"21:00")
           + ROW.replace(b"19", b"80").replace(b"Twin Cities", b"Northern Twin Cities Metro")
           + ROW.replace(b"19", b"99").replace(b"|O|", b"|F|")
           + ROW.replace(b"19", b"92").replace(b"|O|", b"|Y|"))
    data = aq.observation(raw, NOW)
    assert data["aqi"] == 43 and data["pollutant"] == "OZONE"
    assert data["observedAt"] == "2026-12-21T04:00:00+00:00"


def test_daylight_time_and_zero():
    raw = ROW.replace(b"12/20", b"07/20").replace(b"CST", b"CDT").replace(b"19", b"0")
    data = aq.observation(raw, NOW.replace(month=7))
    assert data["observedAt"] == "2026-07-21T03:00:00+00:00" and data["aqi"] == 0


def test_collector_keeps_previous_on_bad_or_regressing_feed():
    store = MemoryStore()
    aq.collect(store, NOW, lambda url: ROW)
    for bad in (b"", b"broken", ROW.replace(b"19", b"-1"), ROW.replace(b"19", b""),
                ROW.replace(b"22:00", b"23:00"), ROW.replace(b"22:00", b"19:00")):
        with pytest.raises(ValueError):
            aq.collect(store, NOW, lambda url: bad)
    aq.collect(store, NOW, lambda url: ROW.replace(b"22:00", b"21:00"))
    assert store.read_json("live/aqi.json")["observedAt"] == "2026-12-21T04:00:00+00:00"


def test_scheduler_and_public_snapshot():
    store = MemoryStore()
    with patch.object(collector, "get_store", return_value=store), patch.object(weather, "utcnow", return_value=NOW), \
            patch.object(aq, "download", return_value=ROW):
        assert collector.app.test_client().post("/collect/air-quality").status_code == 200
    assert store.writes == ["live/aqi.json"]
    client = weather.app.test_client()
    with patch.object(weather, "get_store", return_value=store), patch.object(weather, "_cache", {}), \
            patch.object(weather, "utcnow", return_value=NOW) as clock:
        data = client.get("/api/aqi").get_json()
        assert data["aqi"] == 19 and not data["stale"] and "frames" not in data
        clock.return_value = NOW + timedelta(hours=2, minutes=47)
        assert client.get("/api/aqi").get_json()["stale"]
        assert client.get("/api/air-quality").status_code == 404
        assert client.get("/api/prepared/air-quality/mn-region-v1/20261220220000.png").status_code == 404
