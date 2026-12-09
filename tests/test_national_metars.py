from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import gzip

import app
import national_metars as usa
from metar_clouds import reported_slp, ready_plot_frames


def test_metar_slp_and_region_rules():
    assert reported_slp("METAR KMSP 090053Z A3000 RMK AO2 SLP045") == 1004.5
    assert reported_slp("METAR PAFA 090053Z A2930 RMK SLP935=") == 993.5
    assert reported_slp("METAR PAFA 090053Z A2992 RMK AO2 SLPNO", "1013.2") is None
    assert reported_slp("METAR KMSP 090053Z A3000 RMK AO2") is None
    assert usa.region_for("PASY", 52.7, 174.1) == "alaska"
    assert usa.region_for("PHNL", 21.3, -157.9) == "hawaii"
    assert usa.region_for("CYVR", 49.2, -123.2) is None
    assert usa.region_for("PGUM", 13.5, 144.8) is None


def test_national_hourly_and_gzip_preserve_only_reported_slp():
    now = datetime(2026, 12, 9, 1, 9, tzinfo=timezone.utc)
    hour = now.replace(minute=0)
    rows = []
    for i in range(4):
        for code, lat, lon, slp in [("KMSP", 44.88, -93.23, 1018.1),
                                    ("PASY", 52.7, 174.1, 993.5),
                                    ("PHNL", 21.3, -157.9, None)]:
            stamp = hour - timedelta(hours=i, minutes=7)
            rows.append(dict(station=code, lat=lat, lon=lon, time=app.iso(stamp),
                             slpHpa=slp, reportType="METAR", temp=14, dewp=10,
                             wspd=5, wdir=180, receiptTime=app.iso(stamp)))
    rows.append({**rows[0], "reportType": "SPECI", "slpHpa": 1049})
    history = usa.merge([], rows, now)
    assert len(ready_plot_frames(history)) == 4
    assert history[-1]["stations"][0]["slpHpa"] == 1018.1
    assert history[-1]["stations"][1]["lon"] == -185.9
    with patch("app.prepared_hourly_snapshot", return_value={"history": history, "checkedAt": app.iso(now)}), \
            patch("app.utcnow", return_value=now):
        response = app.app.test_client().get("/api/metar-usa", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers["Content-Encoding"] == "gzip"
    import json
    decoded = json.loads(gzip.decompress(response.data))
    assert decoded["regions"] == usa.REGIONS
    assert decoded["history"][-1]["stations"][2]["slpHpa"] is None
    assert "receiptTime" not in decoded["history"][-1]["stations"][2]
