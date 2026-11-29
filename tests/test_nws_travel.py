from datetime import datetime, timezone

import app
import nws_travel as travel


def test_city_and_zip_search_checks_state_and_preserves_ambiguity(monkeypatch):
    catalog = [
        ("mankato", {"label": "Mankato, MN", "state": "MN", "official": "Mankato city", "lat": 44.17, "lon": -93.98}),
        ("mankato", {"label": "Mankato, KS", "state": "KS", "official": "Mankato city", "lat": 39.78, "lon": -98.21}),
    ]
    zip_hit = {"label": "ZIP 00601", "lat": 18.18, "lon": -66.75}
    monkeypatch.setattr(travel, "gazetteer", lambda kind: catalog if kind == "place" else {"00601": zip_hit})
    client = app.app.test_client()

    assert len(client.get("/api/nws/places?q=Mankato").json["places"]) == 2
    for query in ("Mankato, MN", "mankato mn", "Man, MN"):
        place, = client.get("/api/nws/places", query_string={"q": query}).json["places"]
        assert place == {"label": "Mankato, MN", "lat": 44.17, "lon": -93.98}
    assert client.get("/api/nws/places?q=00601").json["places"] == [zip_hit]
    assert client.get("/api/nws/places?q=Mankato,AK").json["places"] == []
    assert client.get("/api/nws/weather?lat=NaN&lon=-94").status_code == 400


def test_nws_weather_handles_partial_data_and_converts_observations(monkeypatch):
    now = datetime.now(timezone.utc).isoformat()
    grid = "/gridpoints/MPX/84,34"
    data = {
        "/points/44.1711,-93.9750": {"properties": {"gridId": "MPX", "gridX": 84, "gridY": 34,
            "timeZone": "America/Chicago", "radarStation": "KMPX"}},
        grid + "/stations": {"features": [{"properties": {"stationIdentifier": "KMKT", "name": "Mankato Regional Airport"}}]},
        "/stations/KMKT/observations/latest": {"properties": {"timestamp": now, "textDescription": "Fair",
            "temperature": {"unitCode": "wmoUnit:degC", "value": 10},
            "windSpeed": {"unitCode": "wmoUnit:km_h-1", "value": 16.09344},
            "barometricPressure": {"unitCode": "wmoUnit:Pa", "value": 101591.67}}},
        grid + "/forecast": {"properties": {"periods": [{"name": "Tonight", "temperature": 40,
            "probabilityOfPrecipitation": {"value": 15}, "detailedForecast": "A chance of showers."}]}},
        "/alerts/active?point=44.1711,-93.9750": {"features": []},
    }

    def read(path):
        if path not in data:
            raise OSError("Test upstream outage")
        return data[path]

    monkeypatch.setattr(travel, "read", read)
    travel.cached_weather.cache_clear()
    travel.point_details.cache_clear()
    try:
        response = app.app.test_client().get("/api/nws/weather?lat=44.1711&lon=-93.975")
        assert response.status_code == 200
        result = response.json
        obs = result["observation"]
        assert (obs["station"], obs["temperature"], obs["windSpeed"], obs["pressure"]) == ("KMKT", 50, 10, 30)
        assert result["timeZone"] == "America/Chicago"
        assert result["forecast"]["periods"][0]["precip"] == 15
        assert result["alerts"] == []
        assert result["hourly"] is None
        assert result["links"]["radar"] == "https://radar.weather.gov/station/KMPX/standard"
    finally:
        travel.cached_weather.cache_clear()
        travel.point_details.cache_clear()
