from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

import pytest

import verify_weather_release as verify


def test_transient_503_is_retried_without_hiding_a_permanent_404():
    unavailable = HTTPError('https://example.test/', 503, 'Unavailable', {}, None)
    with patch.object(verify, 'urlopen', side_effect=[unavailable, BytesIO(b'healthy')]) as request, patch.object(verify.time, 'sleep'):
        assert verify.read('https://example.test', '/') == 'healthy'
        assert request.call_count == 2
    missing = HTTPError('https://example.test/', 404, 'Missing', {}, None)
    with patch.object(verify, 'urlopen', side_effect=missing) as request:
        with pytest.raises(HTTPError): verify.read('https://example.test', '/')
        assert request.call_count == 1


def test_forecast_repair_requires_same_existing_delay_and_valid_text():
    from datetime import datetime, timezone, timedelta
    now = datetime.now(timezone.utc)
    source = {"updatedAt": "old", "checkedAt": "checked", "location": "Hopkins, MN", "stale": True,
              "periods": [{"startTime": (now-timedelta(hours=1)).isoformat(),
                           "endTime": (now+timedelta(hours=1)).isoformat(), "detailedForecast": "Snow"}]}
    assert verify.same_delayed_forecast(source, source)
    assert not verify.same_delayed_forecast(source, None)
    assert not verify.same_delayed_forecast(source, dict(source, stale=False))
    assert not verify.same_delayed_forecast(dict(source, checkedAt="older"), source)
    assert not verify.same_delayed_forecast(dict(source, periods=[]), source)
    source["periods"][0]["endTime"] = (now-timedelta(seconds=1)).isoformat()
    assert not verify.same_delayed_forecast(source, source)
