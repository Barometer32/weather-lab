from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import app
import nbm_grid as grid

CYCLE = datetime(2026, 11, 29, 14, tzinfo=timezone.utc)
NOW = CYCLE + timedelta(hours=1)


def point(lead):
    return {
        "grid": [44.934, -93.3991], "temp": 273.15 + lead / 2, "dew": 270, "sky": 50,
        "direction": 320, "speed": 4, "gust": 8, "precip": lead / 4, "pop1": lead,
        "base": 900, "ceiling": 1500, "layer1": 20, "layer2": 30, "layer3": 0, "solar": 100,
        "pop6": 28, "pop12": 45,
    }


def snapshot(leads):
    return {"cycle": grid.iso(CYCLE), "checkedAt": grid.iso(NOW), "points": [point(lead) for lead in leads]}


def test_rows_begin_after_observation_and_use_next_hours_precipitation():
    data = snapshot(grid.HOURLY_LEADS)
    rows = grid.hourly_rows(data, NOW, NOW)
    assert len(rows) == 24
    first, last = rows[0], rows[-1]
    assert (first["time"], first["endTime"]) == ("2026-11-29T16:00:00Z", "2026-11-29T17:00:00Z")
    assert (first["temp"], first["precip"], first["amount"]) == (34, 3, .0295)
    assert (first["base"], first["ceiling"], first["layers"]) == (2953, 4921, [20, 30, 0])
    assert (last["time"], last["endTime"], last["precip"]) == ("2026-11-30T15:00:00Z", "2026-11-30T16:00:00Z", 26)
    assert grid.hourly_rows(data, NOW, NOW - grid.HOUR)[0]["time"] == grid.iso(NOW)
    assert grid.hourly_rows(data, NOW)[0]["time"] == first["time"]


def test_collector_publishes_only_complete_snapshots_and_paces_downloads():
    class Store(dict):
        read_json = dict.get

        def write_json(self, key, value):
            self[key] = value

    store = Store()
    waiting = []
    fetches = []

    def fetch(cycle, lead, kind):
        assert cycle == CYCLE
        fetches.append((kind, lead))
        return point(lead)

    with patch.object(grid, "ready_cycle", side_effect=lambda _kind, _now, previous: None if previous else CYCLE):
        status = grid.collect(store, NOW, fetch=fetch, clock=lambda: 0, wait=waiting.append)
        assert status["fieldsReady"] == 4
        assert len(fetches) == 4 and all(delay == 10 for delay in waiting)
        assert f"live/{grid.HOURLY}.json" not in store
        for _ in range(15):
            grid.collect(store, NOW, fetch=fetch, clock=lambda: 0, wait=waiting.append)
    assert len(store[f"live/{grid.HOURLY}.json"]["points"]) == len(grid.HOURLY_LEADS)
    assert len(store[f"live/{grid.OUTLOOK}.json"]["points"]) == len(grid.OUTLOOK_LEADS)
    assert store[grid.STAGING] == {}


def test_incomplete_grib_is_rejected():
    with pytest.raises(ValueError, match="complete GRIB2"):
        list(grid.grib_messages(b"GRIB" + b"\0" * 12 + b"7777"))


def test_api_outlook_and_hourly_use_prepared_grids():
    cycle = CYCLE.replace(hour=12)
    extended = {**snapshot(grid.OUTLOOK_LEADS), "cycle": grid.iso(cycle), "stale": False}
    datasets = {grid.HOURLY: {**snapshot(grid.HOURLY_LEADS), "stale": False}, grid.OUTLOOK: extended}
    with patch.object(app, "prepared_snapshot", side_effect=lambda name, _: datasets.get(name)), patch.object(app, "utcnow", return_value=NOW):
        response = app.app.test_client().get("/api/nbm")
    assert response.status_code == 200
    data = response.json
    assert data["outlookCycle"] == grid.iso(cycle)
    assert len(data["hourly"]) == 24 and len(data["outlook"]) == 14
    assert data["hourly"][0]["time"] == "2026-11-29T16:00:00Z"
    assert "45% chance" in data["outlook"][1]["text"]
