from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import app
from metar_clouds import LOOP_VERSION


def test_current_uses_map_reports_when_archive_is_ahead():
    start = datetime(2026, 12, 4, tzinfo=timezone.utc)
    names = ["KMSP", "KMIC", "KFCM", "KORD"]

    def frame(i, temp):
        return {"hour": app.iso(start + timedelta(hours=i)), "stations": [
            {"station": name, "lat": 44.9, "lon": -93.2, "tempF": temp, "dewpointF": temp - 5,
             "reportType": "METAR", "wind": {"speedMph": 10, "direction": 0}}
            for name in names
        ]}

    archive = {"history": [frame(i, 40) for i in range(2, 14)], "checkedAt": app.iso(start + timedelta(hours=13))}
    loop = {"history": [frame(i, 41) for i in range(8, 12)], "loopVersion": LOOP_VERSION,
            "checkedAt": app.iso(start + timedelta(hours=11, minutes=3))}
    with patch.object(app, "prepared_hourly_snapshot", side_effect={"metar-loop": loop, "metar-clouds": archive}.__getitem__), \
         patch.object(app, "utcnow", return_value=start + timedelta(hours=13)):
        client = app.app.test_client()
        response = client.get("/api/current")
        assert response.status_code == 200
        data = response.json
        assert data["checkedAt"] == loop["checkedAt"]
        assert [item["hour"] for item in data["history"]] == [app.iso(start + timedelta(hours=i)) for i in range(12)]
        assert data["history"][0]["stations"] == data["history"][1]["stations"] == []
        assert all(station["tempF"] == 40 for hour in data["history"][2:8] for station in hour["stations"])
        metars = client.get("/api/station-plots?view=loop").json
        for current, mapped in zip(data["history"][-4:], metars["history"]):
            assert current == {**mapped, "stations": [s for s in mapped["stations"] if s["station"] != "KORD"]}
