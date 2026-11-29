from datetime import UTC, datetime, timedelta
from math import asin, cos, radians, sin, sqrt
from unittest.mock import patch

from app import app, iso
from expmetar import EARTH_MILES, METRO, overrides, prepare


HOUR = datetime(2026, 11, 29, 0, tzinfo=UTC)
CATALOG = {"KFCM": (44.83215, -93.47049), "KMIC": (45.0623, -93.35108),
           "KMSP": (44.88523, -93.23132), "KCFE": (45.1601, -93.84605),
           "KSTC": (45.54656, -94.05989), "KRNH": (45.14833, -92.53804)}


def report(station, minute, temperature, report_type="METAR", direction=340):
    return {"station": station, "time": iso(HOUR - timedelta(minutes=60 - minute)),
            "reportType": report_type, "temp": temperature, "dewp": 0,
            "wspd": 4, "wdir": direction}


def distance(lat, lon, report):
    a, b, c, d = map(radians, [lat, lon, report["lat"], report["lon"]])
    return 2 * EARTH_MILES * asin(sqrt(sin((a-c)/2)**2 + cos(a)*cos(c)*sin((b-d)/2)**2))


def test_uses_latest_official_reports_and_equidistant_centers():
    routine = [report("KFCM", 53, 1), report("KMSP", 53, 3, direction=20),
               report("KSTC", 56, 10), report("KRNH", 55, 11)]
    extra = [report("KMIC", 40, 4, direction="VRB"), report("KMIC", 39, 20),
             report("KFCM", 58, 8), report("KFCM", 59, 30, "SPECI"),
             report("KCFE", 44, 9)]
    data = {"checkedAt": iso(HOUR), "history": [{"hour": iso(HOUR), "stations": routine}]}
    data["experimentReports"] = overrides(data["history"], extra, HOUR)
    assert {(r["station"], datetime.fromisoformat(r["time"]).minute)
            for r in data["experimentReports"]} == {("KMIC", 40), ("KFCM", 58), ("KCFE", 44)}

    sites = {code: coords for code, coords in CATALOG.items() if code != "KRNH"}
    result = prepare(data, sites)
    points = result["history"][0]["plots"]
    assert {r["station"] for point in points for r in point["reports"]} == set(sites)
    metro = next(point for point in points if point["isMetro"])
    assert tuple(report["station"] for report in metro["reports"]) == METRO
    assert (metro["tempF"], metro["dewpointF"], metro["wind"]["speedMph"]) == (41, 32, 5)
    assert metro["wind"]["direction"] % 360 == 0
    for point in points:
        distances = [distance(point["lat"], point["lon"], row) for row in point["reports"]]
        assert max(distances) - min(distances) < 1e-7

    with patch("app.prepared_hourly_snapshot", return_value=result):
        assert app.test_client().get("/api/expmetar").json == result
    with patch("app.prepared_hourly_snapshot", return_value=None):
        assert app.test_client().get("/api/expmetar").status_code == 503
