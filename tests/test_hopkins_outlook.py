from datetime import datetime, timezone
from io import BytesIO
import json
import app as weather


def test_hopkins_outlook_rolls_and_caches(monkeypatch):
    now = 1800000000
    times = [now + i * 3600 for i in range(48)]
    payload = json.dumps({"hourly": {"time": times, "us_aqi": list(range(48))}}).encode()
    calls = []

    def get(req, timeout):
        calls.append(req.full_url)
        return BytesIO(payload)

    monkeypatch.setattr(weather, "_aqi_series", {})
    monkeypatch.setattr(weather, "_aqi_retry", 0)
    monkeypatch.setattr(weather, "urlopen", get)
    monkeypatch.setattr(weather, "utcnow", lambda: datetime.fromtimestamp(now, timezone.utc))
    client = weather.app.test_client()
    assert client.get("/api/aqi-forecast").get_json()["values"] == list(range(1, 25))
    now += 3600
    assert client.get("/api/aqi-forecast").get_json()["hours"] == times[2:26]
    assert len(calls) == 1
    now += 30 * 3600
    assert client.get("/api/aqi-forecast").status_code == 503
