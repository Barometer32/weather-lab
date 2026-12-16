from datetime import timedelta
from unittest.mock import patch

import pytest

import app
import collector
import deploy_airport_plots as deploy
import metar_clouds as m
from test_cloud_views import NOW, metar, xml
from test_realtime import MemoryStore


@pytest.mark.parametrize("groups, miles, wx", [
    ("1 3/4SM -SN BR", "1.75", "-SN BR"), ("M1/4SM +SN FZFG", "<0.25", "+SN FZFG"),
    ("10SM", "10", ""), ("P6SM VCTS", ">6", "VCTS"), ("1/2SM -FZRA", "0.5", "-FZRA"),
    ("TEMPO 1SM +SN", None, ""), ("0SM FG", "0", "FG"), ("", None, ""), ("2SM -RASN", "2", "-RASN")])
def test_old_snapshot_weather(groups, miles, wx):
    raw = f"METAR KMSP 161553Z 27008KT {groups} OVC004 00/M01 A2999 RMK VIS 3SM SN"
    assert m.plot_weather({"rawOb":raw}) == {"visibilityMi":miles, "wxString":wx}
    assert m.plot_weather({}) == {"visibilityMi":None, "wxString":None}


def test_collector_and_fast_api_publish_real_reports():
    reports = xml(*(metar(station=code, stamp=(NOW-timedelta(hours=i, minutes=7)).isoformat(),
                          raw=f"METAR {code} 100153Z 27008KT 3SM -SN OVC009",
                          extra="<wx_string>-SN</wx_string><visibility_statute_mi>3</visibility_statute_mi>")
                    for code in ("KMSP","KCFE") for i in range(4)))
    store = MemoryStore()
    rows = m.parse_reports(reports, NOW)
    with patch("metar_history.fetch_history", return_value={"reports": rows}), patch("app.get_reports",return_value=[]):
        collector.collect_metar_clouds(store, NOW)
    app._cache.clear()
    with patch("app.get_store", return_value=store), patch("app.utcnow",return_value=NOW), patch("app.download") as source:
        feed = app.app.test_client().get("/api/station-plots?view=loop").json
    source.assert_not_called()
    assert feed["loopVersion"] == m.LOOP_VERSION and len(feed["history"]) == 4
    for frame in feed["history"]:
        assert {s["station"] for s in frame["stations"]} == {"KCFE", "KMSP"}
        for s in frame["stations"]:
            assert s["visibilityMi"] == "3" and s["wxString"] == "-SN"
            assert "rawOb" not in s
    app._cache.clear()


@pytest.mark.parametrize("failure", ["assets","collector","website",None])
def test_release_gates_and_rollback(monkeypatch, failure):
    before = {deploy.WEB:"web-old", deploy.COLLECTOR:"collector-old"}
    routes = before.copy()
    switched = []
    def service(name,region):
        return {"status":{"traffic":[{"revisionName":routes[name],"percent":100},
                                     {"tag":"plots-test","revisionName":deploy.WEB+"-plots-test","url":"preview"}]}}
    def change(name,revision):
        routes[name]=revision
        switched.append(name)
    def check(step):
        if step==failure:
            raise RuntimeError(step)
    def run(*args,write):
        assert write and args == ("scheduler","jobs","run","weather-live-metar-clouds",deploy.LOCATION)
    monkeypatch.setattr(deploy,"service",service)
    monkeypatch.setattr(deploy,"stage",lambda name,tag,image:name+"-"+tag)
    monkeypatch.setattr(deploy,"traffic",change)
    monkeypatch.setattr(deploy,"cloud",run)
    monkeypatch.setattr(deploy,"retry",lambda desc,fn,*args:fn())
    monkeypatch.setattr(deploy,"verify_assets",lambda url:check("assets"))
    monkeypatch.setattr(deploy,"check_hourly",lambda url:check("collector" if url=="preview" else "website"))
    if failure:
        with pytest.raises(RuntimeError,match=failure):
            deploy.release(before,"plots-test","image")
        assert routes == before
        if failure=="assets": assert not switched
        if failure=="collector": assert deploy.WEB not in switched
    else:
        deploy.release(before,"plots-test","image")
        assert switched == [deploy.COLLECTOR,deploy.WEB]
