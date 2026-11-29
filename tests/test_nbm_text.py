from datetime import datetime, timezone
from unittest.mock import patch

import pytest

import app
import nbm_text as nbm

CYCLE = datetime(2026, 11, 29, 14, tzinfo=timezone.utc)
NOW = CYCLE + nbm.ONE_HOUR


def hourly_bulletin(station, delta):
    fields = {
        "UTC": [(CYCLE + n * nbm.ONE_HOUR).hour for n in range(1, 26)],
        "TMP": [n + delta for n in range(1, 26)],
        "P01": [n + delta for n in range(1, 26)],
        "Q01": [n + delta for n in range(1, 26)],
        "CIG": [-88] * 25,
    }
    lines = [
        f" {name} " + "".join(f"{item:>3}" for item in cells)
        for name, cells in fields.items()
    ]
    return "\n".join([f" {station} NBM NBH GUIDANCE 11/29/2026 1400 UTC", *lines, "", ""]).encode()


def forecast_hours():
    bulletins = b"".join(hourly_bulletin(station, delta) for station, delta in zip(nbm.STATIONS, (0, 3, 6)))
    cards, offsets = nbm.read_cards(bulletins.splitlines(keepends=True), CYCLE, "NBH", offset=512)
    assert offsets["KFCM"] == 512
    assert len(set(offsets.values())) == 3
    content = {station: nbm.parse_card(card, CYCLE, "NBH") for station, card in cards.items()}
    return nbm.forward_hours(nbm.blend_bulletin(content, "NBH"))


def test_three_station_average_and_ending_precipitation_hour():
    data = {"hours": forecast_hours()}
    rows = nbm.hourly_rows(data, NOW, NOW)
    assert len(rows) == 24
    assert rows[0]["time"] == "2026-11-29T16:00:00Z"
    assert rows[0]["endTime"] == "2026-11-29T17:00:00Z"
    assert rows[0]["temp"] == 5 and rows[0]["noCeiling"]
    assert rows[0]["precip"] == 6
    assert rows[0]["amount"] == pytest.approx(.06)
    assert rows[-1]["precip"] is None and rows[-1]["amount"] is None
    assert nbm.hourly_rows(data, NOW, NOW - nbm.ONE_HOUR)[0]["time"] == nbm.iso(NOW)


def test_range_cutoff_does_not_accept_a_partial_station_card():
    complete = hourly_bulletin("KFCM", 0) + hourly_bulletin("KMIC", 0)
    bulletin = complete + hourly_bulletin("KMSP", 0).rstrip()
    with pytest.raises(ValueError, match="Complete NBH cards unavailable for KMSP"):
        nbm.read_cards(bulletin.splitlines(keepends=True), CYCLE, "NBH")


def test_cloud_heights_and_circular_wind_direction():
    rows = [
        {"CIG": 20, "LCB": 15, "WSP": 10, "WDR": 35, "SKY": 40},
        {"CIG": -88, "LCB": -88, "WSP": 10, "WDR": 1, "SKY": 60},
        {"CIG": 40, "LCB": 35, "WSP": 0, "WDR": 0, "SKY": 80},
    ]
    result = nbm.blend_conditions(rows, "NBH")
    assert result["ceiling"] == 3000 and result["base"] == 2500
    assert result["speed"] == 8 and result["direction"] % 360 == 0
    assert not result["noCeiling"] and result["sky"] == 60


def test_outlook_keeps_a_partial_period_covered_by_the_current_hour():
    now = datetime(2026, 11, 29, 23, 30, tzinfo=timezone.utc)
    condition = nbm.blend_conditions([{"TMP": 32, "SKY": 82, "WSP": 2}] * 3, "NBH")
    hours = nbm.forward_hours({"2026-11-29T23:00:00Z": condition})
    periods = nbm.narrative(hours, {}, now)
    assert periods[0]["end"] == "2026-11-30T00:00:00Z"
    assert "High near 32°F" in periods[0]["text"]


def test_api_uses_latest_observation_and_three_station_snapshot():
    stored = {"stations": list(nbm.STATIONS), "cycle": nbm.iso(CYCLE), "checkedAt": nbm.iso(NOW),
              "stale": False, "hours": forecast_hours(), "extended": {}}
    datasets = {nbm.SNAPSHOT: stored, "metar-clouds": {"observationReports": []}}
    with patch.object(app, "prepared_snapshot", side_effect=lambda name, _: datasets.get(name)), \
         patch.object(app, "utcnow", return_value=NOW), \
         patch.object(app, "observation_history", return_value=[{"hour": nbm.iso(NOW - nbm.ONE_HOUR)}]):
        response = app.app.test_client().get("/api/nbm")
    assert response.status_code == 200
    assert response.json["stations"] == list(nbm.STATIONS)
    assert response.json["hourly"][0]["time"] == nbm.iso(NOW)
