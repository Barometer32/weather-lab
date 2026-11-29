from datetime import UTC, datetime, timedelta
from math import isclose
from unittest.mock import patch

from app import app, iso
from expmetar import HENNEPIN_FIPS, METRO, county_centers, distance_miles, inverse_distance, overrides, prepare


HOUR = datetime(2026, 11, 29, 0, tzinfo=UTC)
CATALOG = {"KFCM": (44.83215, -93.47049), "KMIC": (45.0623, -93.35108),
           "KMSP": (44.88523, -93.23132), "KCFE": (45.1601, -93.84605),
           "KSTC": (45.54656, -94.05989), "KRNH": (45.14833, -92.53804)}


def report(station, minute, temperature, report_type="METAR", direction=340):
    return {"station": station, "time": iso(HOUR - timedelta(minutes=60 - minute)),
            "reportType": report_type, "temp": temperature, "dewp": 0,
            "wspd": 4, "wdir": direction}


def test_center_weights_are_normalized_and_handle_coincident_sites():
    assert all(isclose(a, b) for a, b in zip(inverse_distance([10, 20, 20]), [.5, .25, .25]))
    assert inverse_distance([0, 10, 20]) == [1, 0, 0]
    assert inverse_distance([0, 0, 20]) == [.5, .5, 0]


def test_keeps_hennepin_and_weights_all_other_counties_with_three_reports():
    routine = [report("KFCM", 53, 1), report("KMSP", 53, 3, direction=20),
               report("KSTC", 56, 10), report("KRNH", 55, 11)]
    extra = [report("KMIC", 40, 4, direction="VRB"), report("KMIC", 39, 20),
             report("KFCM", 58, 8), report("KFCM", 59, 30, "SPECI"),
             report("KCFE", 44, 9)]
    data = {"checkedAt": iso(HOUR), "history": [{"hour": iso(HOUR), "stations": routine}]}
    data["experimentReports"] = overrides(data["history"], extra, HOUR)
    assert {(r["station"], datetime.fromisoformat(r["time"]).minute)
            for r in data["experimentReports"]} == {("KMIC", 40), ("KFCM", 58), ("KCFE", 44)}

    result = prepare(data, CATALOG)
    points = {point["countyId"]: point for point in result["history"][0]["plots"]}
    assert len(points) == 87
    metro = points[HENNEPIN_FIPS]
    assert tuple(report["station"] for report in metro["reports"]) == METRO
    assert (metro["tempF"], metro["dewpointF"], metro["wind"]["speedMph"]) == (41, 32, 5)
    assert metro["wind"]["direction"] % 360 == 0
    assert isclose(metro["lat"], 44.94112868626024)
    assert isclose(metro["lon"], -93.38739970922346)
    assert all(report["weight"] == 1 / 3 for report in metro["reports"])
    assert all(isclose(distance_miles(metro["lat"], metro["lon"], CATALOG[code]), 8.6, abs_tol=.05)
               for code in METRO)

    for county in county_centers():
        if county["fips"] == HENNEPIN_FIPS:
            continue
        point = points[county["fips"]]
        assert (point["lat"], point["lon"]) == (county["lat"], county["lon"])
        assert not point["isMetro"]
        nearest = sorted((distance_miles(county["lat"], county["lon"], site), code)
                         for code, site in CATALOG.items())[:3]
        inverse_total = sum(1 / distance for distance, _ in nearest)
        for source, (distance, station) in zip(point["reports"], nearest):
            assert source["station"] == station
            assert source["distanceMiles"] == round(distance, 1)
            assert isclose(source["weight"], 1 / distance / inverse_total)

    with patch("app.prepared_hourly_snapshot", return_value=result):
        assert app.test_client().get("/api/expmetar").json == result
    with patch("app.prepared_hourly_snapshot", return_value=None):
        assert app.test_client().get("/api/expmetar").status_code == 503
    old_snapshot = {key: value for key, value in result.items() if key != "plotMethod"}
    with patch("app.prepared_hourly_snapshot", return_value=old_snapshot):
        assert app.test_client().get("/api/expmetar").status_code == 503



def test_county_weights_apply_to_temperature_dewpoint_and_wind(monkeypatch):
    county = {"fips": "27001", "name": "Aitkin County", "lat": 45, "lon": -94}
    catalog = {"KAAA": (45.1, -94), "KBBB": (45.2, -94), "KCCC": (44.8, -94), "KDDD": (45.3, -94)}
    monkeypatch.setattr("expmetar.county_centers", lambda: [county])
    rows = [report("KAAA", 53, 20, direction=350), report("KBBB", 53, 0, direction=10),
            report("KCCC", 53, 0, direction=10), report("KDDD", 53, 30, direction=180)]
    rows[0].update(dewp=10, wspd=10)
    rows[1].update(dewp=-10, wspd=2)
    rows[2].update(dewp=-10, wspd=2)
    data = {"checkedAt": iso(HOUR), "history": [{"hour": iso(HOUR), "stations": rows}]}
    point, = prepare(data, catalog)["history"][0]["plots"]
    assert (point["tempF"], point["dewpointF"], point["wind"]["speedMph"]) == (50, 32, 7)
    assert point["wind"]["direction"] == 353
