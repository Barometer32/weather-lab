from datetime import timedelta
from unittest.mock import patch
import pytest
import collector
import metar_clouds
from test_metar_history_restore import Store,archive,HOUR,xml,xml_report
import metar_history


@pytest.fixture(autouse=True)
def archive_fallback_only():
    # These tests exercise archive retry behavior when bulk data is unavailable.
    with patch('collector.weather.download',return_value=xml()):
        with patch('collector.weather.get_reports',return_value=[]):
            yield


def saved_store():
    store=Store();metar_history.publish_history(archive(),store,HOUR)
    return store


def fresh(station):
    return metar_clouds.parse_reports(xml(xml_report(HOUR-timedelta(minutes=7),station=station)),HOUR)


def test_hour_is_revisited_every_two_minutes_including_after_20():
    store=saved_store()
    with patch('metar_history.fetch_history',side_effect=[{'reports':fresh('KFCM')},{'reports':fresh('KDEH')},{'reports':fresh('KSTP')}]) as source:
        collector.collect_metar_clouds(store,HOUR+timedelta(minutes=2))
        collector.collect_metar_clouds(store,HOUR+timedelta(minutes=3))
        assert source.call_count==1,'duplicate calls in one two-minute slot reuse the prepared result'
        collector.collect_metar_clouds(store,HOUR+timedelta(minutes=20))
        assert source.call_count==2,'a nonempty partial hour must not stop catch-up downloads'
        collector.collect_metar_clouds(store,HOUR+timedelta(minutes=22))
        assert source.call_count==3,'later corrections still update on two-minute checks'
    assert {r['station'] for r in store.data['live/metar-clouds.json']['stations']}=={'KMSP','KFCM','KDEH','KSTP'}
    assert len(store.data['live/metar-clouds.json']['history'])==12


@pytest.mark.parametrize("arrival_minute,accepted", [(14, True), (16, False)])
def test_current_cutoff_is_independent_of_the_maps_and_persists(arrival_minute, accepted):
    store = saved_store()
    last_complete = HOUR - timedelta(hours=1)
    oldest = last_complete - timedelta(hours=12)
    archive_rows = [{"icaoId": station, "metarType": "METAR", "temp": 10, "dewp": 5,
                     "wspd": 3, "wdir": 90, "obsTime": (hour-timedelta(minutes=7)).timestamp()}
                    for hour in (last_complete, oldest) for station in ("KMSP", "KFCM", "KMIC")]
    next_hour = HOUR + timedelta(hours=1)
    next_reports = metar_clouds.parse_reports(xml(*(xml_report(next_hour-timedelta(minutes=7), station)
                                                     for station in ("KMSP", "KFCM", "KMIC"))), next_hour)
    batches = [{"reports": reports} for reports in (fresh("KFCM"), fresh("KMIC"), next_reports)]
    with patch("app.get_reports", return_value=archive_rows) as seed, \
            patch("metar_history.fetch_history", side_effect=batches):
        collector.collect_metar_clouds(store, HOUR + timedelta(minutes=2))
        initial = store.data["live/metar-clouds.json"]
        waiting = metar_clouds.current_hourly_view(initial, HOUR + timedelta(minutes=14))
        assert waiting["pending"] and waiting["nextCheckAt"] == metar_clouds.iso(HOUR + timedelta(minutes=15))
        assert waiting["history"][0]["hour"] == metar_clouds.iso(last_complete)
        assert waiting["history"][-1]["hour"] == metar_clouds.iso(oldest)
        assert waiting["history"][-1]["available"]
        collector.collect_metar_clouds(store, HOUR + timedelta(minutes=arrival_minute))
        saved = store.data["live/metar-clouds.json"]
        current = metar_clouds.current_hourly_view(saved, HOUR + timedelta(minutes=16))
        assert not current["pending"] and current["history"][0]["available"]
        assert current["history"][0]["hour"] == metar_clouds.iso(HOUR if accepted else last_complete)
        if not accepted:
            assert current["history"] == waiting["history"]
        assert {row["station"] for row in saved["stations"]} == {"KMSP", "KFCM", "KMIC"}
        collector.collect_metar_clouds(store, next_hour + timedelta(minutes=2))
        next_view = metar_clouds.current_hourly_view(store.data["live/metar-clouds.json"], next_hour + timedelta(minutes=2))
        assert next_view["history"][0]["hour"] == metar_clouds.iso(next_hour)
        assert next_view["history"][1]["hour"] == metar_clouds.iso(HOUR)
        assert next_view["history"][1]["available"]
    assert seed.call_count == 3  # Historic gaps are retried on later collector runs.


def test_existing_history_backfills_an_outage_and_publishes_compact_current():
    now = HOUR + timedelta(minutes=20)
    old_hour = HOUR - timedelta(hours=12)
    saved_hours = [{"hour": metar_clouds.iso(hour), "available": True, "tempF": 52,
                    "dewpointF": 40, "wind": {"speedMph": 6, "direction": 180}}
                   for hour in (HOUR, old_hour)]
    store = Store()
    store.write_json("live/metar-clouds.json", {"currentHistory": saved_hours})
    station_ids = ("KMSP", "KFCM", "KMIC")
    reports = [{"icaoId": station, "metarType": "METAR", "temp": 10, "dewp": 5,
                "wspd": 3, "wdir": 90, "obsTime": (HOUR-timedelta(hours=i, minutes=7)).timestamp()}
               for i in range(13) for station in station_ids]
    regional = {"version": 3, "checkedAt": metar_clouds.iso(now), "stations": [], "observationReports": []}
    with patch("metar_clouds.collect", return_value=regional), patch("app.get_reports", return_value=reports) as archive:
        collector.collect_metar_clouds(store, now)
    archive.assert_called_once_with()
    compact = store.read_json("live/metar-current.json")
    assert set(compact) == {"version", "checkedAt", "currentHistory"}
    assert len(compact["currentHistory"]) == 13
    assert [compact["currentHistory"][i] for i in (0, -1)] == saved_hours
    with patch("app.prepared_hourly_snapshot", return_value=compact) as saved, \
            patch("app.utcnow", return_value=now), patch("app.get_reports") as source:
        response = collector.weather.app.test_client().get("/api/current")
    saved.assert_called_once_with("metar-current")
    source.assert_not_called()
    assert response.status_code == 200 and all(row["available"] for row in response.json["history"])


def test_entire_missing_hour_still_retries_after_20_and_preserves_saved_history():
    store=saved_store();original=store.data['live/metar-clouds.json']
    with patch('metar_history.fetch_history',side_effect=TimeoutError('NOAA unavailable')) as source:
        for minute in [24,26]:
            with pytest.raises(TimeoutError):collector.collect_metar_clouds(store,HOUR+timedelta(hours=1,minutes=minute))
    assert source.call_count==2
    assert store.data['live/metar-clouds.json']==original
    public=metar_clouds.current(original,HOUR+timedelta(hours=1,minutes=26))
    assert public['history'][-1]['stations'][0]['station']=='KMSP'
    assert public['history'][-1]['hour']==metar_clouds.iso(HOUR)
    assert public['pendingHour']==metar_clouds.iso(HOUR+timedelta(hours=1))


def test_empty_source_batch_is_not_published_as_a_new_hour():
    store=saved_store();original=store.data['live/metar-clouds.json']
    with patch('metar_history.fetch_history',return_value={'reports':[]}):
        with pytest.raises(ValueError,match='previous data retained'):
            collector.collect_metar_clouds(store,HOUR+timedelta(hours=1,minutes=2))
    assert store.data['live/metar-clouds.json']==original


def test_api_read_at_hour_boundary_keeps_twelve_real_frames_and_actual_times():
    saved=saved_store().data['live/metar-clouds.json']
    for minute in [0,2,10,35]:
        public=metar_clouds.current(saved,HOUR+timedelta(hours=1,minutes=minute))
        assert len(public['history'])==12
        assert all(f['stations'] for f in public['history'])
        assert public['history'][-1]['hour']==metar_clouds.iso(HOUR)
        assert public['stations'][0]['time']==metar_clouds.iso(HOUR-timedelta(minutes=7))
        assert public['checkedAt']==saved['checkedAt']
        assert public['pendingHour']==metar_clouds.iso(HOUR+timedelta(hours=1))


def test_api_advances_to_a_successfully_collected_hour():
    store=saved_store()
    next_hour=HOUR+timedelta(hours=1)
    reports=metar_clouds.parse_reports(xml(xml_report(next_hour-timedelta(minutes=7))),next_hour)
    with patch('metar_history.fetch_history',return_value={'reports':reports}):
        collector.collect_metar_clouds(store,next_hour+timedelta(minutes=5))
    public=metar_clouds.current(store.data['live/metar-clouds.json'],next_hour+timedelta(minutes=6))
    assert public['history'][-1]['hour']==metar_clouds.iso(next_hour)
    assert public['pendingHour'] is None
