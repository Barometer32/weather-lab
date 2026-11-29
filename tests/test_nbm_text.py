from datetime import datetime, timezone
from unittest.mock import patch

import pytest

import app
import nbm_text as nbm

CYCLE = datetime(2026, 11, 29, 14, tzinfo=timezone.utc)
NOW = CYCLE + nbm.ONE_HOUR


def hourly_bulletin():
    fields = {
        "UTC": [(CYCLE + n * nbm.ONE_HOUR).hour for n in range(1, 26)],
        "TMP": list(range(1, 26)),
        "P01": list(range(1, 26)),
        "Q01": list(range(1, 26)),
        "CIG": [-88] * 25,
    }
    lines = [
        f" {name} " + "".join(f"{item:>3}" for item in cells)
        for name, cells in fields.items()
    ]
    return "\n".join([" KFCM NBM NBH GUIDANCE 11/29/2026 1400 UTC", *lines, "", ""]).encode()


def test_station_parser_and_ending_precipitation_hour():
    bulletin = hourly_bulletin()
    lines, offset = nbm.read_card(bulletin.splitlines(keepends=True), CYCLE, "NBH", 512)
    assert offset == 512
    native = nbm.parse_card(lines, CYCLE, "NBH")
    data = {"hours": nbm.forward_hours({stamp: nbm.conditions(row, "NBH") for stamp, row in native.items()})}
    rows = nbm.hourly_rows(data, NOW, NOW)
    assert len(rows) == 24
    assert rows[0]["time"] == "2026-11-29T16:00:00Z"
    assert rows[0]["endTime"] == "2026-11-29T17:00:00Z"
    assert rows[0]["temp"] == 2 and rows[0]["noCeiling"]
    assert rows[0]["precip"] == 3
    assert rows[0]["amount"] == pytest.approx(.03)
    assert rows[-1]["precip"] is None and rows[-1]["amount"] is None
    assert nbm.hourly_rows(data, NOW, NOW - nbm.ONE_HOUR)[0]["time"] == nbm.iso(NOW)


def test_range_cutoff_does_not_accept_a_partial_station_card():
    bulletin = hourly_bulletin().rstrip()
    with pytest.raises(ValueError, match="Complete NBH"):
        nbm.read_card(bulletin.splitlines(keepends=True), CYCLE, "NBH")


def test_outlook_keeps_a_partial_period_covered_by_the_current_hour():
    now = datetime(2026, 11, 29, 23, 30, tzinfo=timezone.utc)
    condition = nbm.conditions({"TMP": 32, "SKY": 82, "WSP": 2}, "NBH")
    hours = nbm.forward_hours({"2026-11-29T23:00:00Z": condition})
    periods = nbm.narrative(hours, {}, now)
    assert periods[0]["end"] == "2026-11-30T00:00:00Z"
    assert "High near 32°F" in periods[0]["text"]


def test_api_uses_latest_observation_and_one_station_snapshot():
    lines, _ = nbm.read_card(hourly_bulletin().splitlines(keepends=True), CYCLE, "NBH")
    hours = nbm.forward_hours({
        stamp: nbm.conditions(row, "NBH") for stamp, row in nbm.parse_card(lines, CYCLE, "NBH").items()
    })
    stored = {"station": "KFCM", "cycle": nbm.iso(CYCLE), "checkedAt": nbm.iso(NOW),
              "stale": False, "hours": hours, "extended": {}}
    datasets = {nbm.SNAPSHOT: stored, "metar-clouds": {"observationReports": []}}
    with patch.object(app, "prepared_snapshot", side_effect=lambda name, _: datasets.get(name)), \
         patch.object(app, "utcnow", return_value=NOW), \
         patch.object(app, "observation_history", return_value=[{"hour": nbm.iso(NOW - nbm.ONE_HOUR)}]):
        response = app.app.test_client().get("/api/nbm")
    assert response.status_code == 200
    assert response.json["station"] == "KFCM"
    assert response.json["hourly"][0]["time"] == nbm.iso(NOW)
