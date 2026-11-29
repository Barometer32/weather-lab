from datetime import datetime, timedelta, timezone
from io import BytesIO

import app
import nbm


CYCLE = datetime(2026, 11, 29, 1, tzinfo=timezone.utc)


def hourly_card(code, temp):
    values = {
        "UTC": [(CYCLE.hour + lead) % 24 for lead in range(1, 26)],
        "TMP": [temp] * 25,
        "DPT": [29] * 25,
        "SKY": [65] * 25,
        "WDR": [36] * 25,
        "WSP": [10] * 25,
        "P01": list(range(25)),
        "CIG": [150, -88] * 12 + [150],
        "LCB": [80] * 25,
        "SOL": [18] * 25,
    }
    lines = [f" {key} " + "".join(f"{value:3d}" for value in cells) for key, cells in values.items()]
    return (f" {code}   NBM  NBH GUIDANCE    11/29/2026  0100 UTC\n" + "\n".join(lines) + "\n\n").encode()


def test_fixed_width_blends_and_only_complete_station_cards():
    file = b"".join(hourly_card(code, temp) for code, temp in zip(nbm.STATIONS, [37, 39, 41]))
    found, offsets = nbm.cards(BytesIO(file), CYCLE, "NBH")
    assert set(found) == set(offsets) == set(nbm.STATIONS)
    rows = nbm.blend_bulletin({code: nbm.parse_card(card, CYCLE, "NBH") for code, card in found.items()}, "NBH")
    first, second = list(rows.values())[:2]
    assert (first["temp"], first["sky"], first["solar"], first["base"], first["ceiling"]) == (39, 65, 180, 8000, 15000)
    assert (first["speed"], first["direction"]) == (12, 360)
    assert second["noCeiling"] and second["ceiling"] is None
    partial, _ = nbm.cards(BytesIO(file[:-2]), CYCLE, "NBH")
    assert "KMIC" not in partial


def test_collector_aligns_precipitation_preserves_current_hour_and_serves_both_views(monkeypatch):
    now = CYCLE + timedelta(minutes=65)
    flat = {code: nbm.parse_card(nbm.cards(BytesIO(hourly_card(code, 39)), CYCLE, "NBH")[0][code], CYCLE, "NBH")
            for code in nbm.STATIONS}
    begin = CYCLE.replace(hour=0)
    extended = {code: {begin + timedelta(hours=24 + 12*i): {"TXN": 40, "SKY": 45, "P12": 20} for i in range(15)}
                for code in nbm.STATIONS}

    class Store:
        data = {}

        def read_json(self, key):
            return self.data.get(key)

        def write_json(self, key, value):
            self.data[key] = value

    store = Store()
    monkeypatch.setattr(nbm, "available", lambda cycle: cycle == CYCLE)
    monkeypatch.setattr(nbm, "fetch_bulletin", lambda cycle, kind, hints: (flat if kind == "NBH" else extended, {}))

    result = nbm.collect(store, now)
    assert result["cycle"] == nbm.iso(CYCLE)
    data = store.read_json(nbm.KEY)
    monkeypatch.setattr(app, "prepared_snapshot", lambda *args: data)
    monkeypatch.setattr(app, "utcnow", lambda: now)
    response = app.app.test_client().get("/api/nbm")
    assert response.status_code == 200
    output = response.json
    assert len(output["hourly"]) == 24 and len(output["outlook"]) == 14
    assert output["hourly"][0]["time"] == "2026-11-29T02:00:00Z"
    assert output["hourly"][0]["precip"] == 1
    assert output["outlook"][1]["text"].startswith("High near 40°F.")
    assert "20% chance of precipitation in the 12-hour period." in output["outlook"][1]["text"]
    assert nbm.collect(store, now)["status"] == "waiting for both station bulletins"
    assert store.read_json(nbm.KEY) is data
