"""The NWS tab is retired. The NBM collector uses its own minute tick."""
from unittest.mock import patch

import app
import collector


def test_nws_forecast_retired():
    with patch("collector.get_store") as store, patch("app.download") as upstream:
        client = app.app.test_client()
        page = client.get("/").get_data(as_text=True)
        assert 'id="tab-nbm"' in page and 'id="tab-forecast"' not in page
        assert client.get("/api/forecast").status_code == 404
        assert collector.app.test_client().post("/collect/forecast").status_code == 204
        store.assert_not_called()
        upstream.assert_not_called()
