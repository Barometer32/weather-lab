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


@pytest.mark.parametrize("arrival_minute,accepted", [(4, True), (6, False)])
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
    arriving = fresh("KMIC")
    arriving[0]["receiptTime"] = metar_clouds.iso(HOUR + timedelta(minutes=arrival_minute))
    batches = [{"reports": reports} for reports in (fresh("KFCM"), arriving, next_reports)]
    with patch("app.get_reports", return_value=archive_rows) as seed, \
            patch("metar_history.fetch_history", side_effect=batches):
        collector.collect_metar_clouds(store, HOUR + timedelta(minutes=2))
        initial = store.data["live/metar-clouds.json"]
        waiting = metar_clouds.current_hourly_view(initial, HOUR + timedelta(minutes=4))
        assert waiting["pending"] and waiting["nextCheckAt"] == metar_clouds.iso(HOUR + timedelta(minutes=5))
        assert waiting["history"][0]["hour"] == metar_clouds.iso(last_complete)
        assert waiting["history"][-1]["hour"] == metar_clouds.iso(oldest)
        assert waiting["history"][-1]["available"]
        collector.collect_metar_clouds(store, HOUR + timedelta(minutes=arrival_minute))
        saved = store.data["live/metar-clouds.json"]
        current = metar_clouds.current_hourly_view(saved, HOUR + timedelta(minutes=6))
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
    assert seed.call_count == 2  # Backfill remains throttled across adjacent checks.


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


@pytest.mark.parametrize("has_routine", [True, False])
def test_57_speci_fallback_is_independent_for_current_and_the_frozen_clouds(has_routine):
    station_ids = ("KMSP", "KFCM", "KMIC")
    routine = [xml_report(HOUR - timedelta(hours=i, minutes=7), station)
               for i in range(4) for station in station_ids
               if has_routine or station != "KFCM" or i > 0]
    previous = metar_clouds.snapshot(metar_clouds.parse_reports(xml(*routine), HOUR), HOUR)
    previous["currentHistory"] = metar_clouds.prepare_current_history(previous, {}, HOUR)
    store = Store()
    store.write_json("live/metar-clouds.json", previous)
    special = xml_report(HOUR - timedelta(minutes=3), "KFCM", kind="SPECI", layers=[("OVC", 1600)])
    special = special.replace("<wind_speed_kt>10", "<wind_speed_kt>14")
    special = special.replace("</METAR>", f"<receipt_time>{metar_clouds.iso(HOUR + timedelta(seconds=18))}</receipt_time></METAR>")
    off_hour = xml_report(HOUR + timedelta(minutes=1), "KFCM", kind="SPECI")

    def download(url):
        if url == metar_clouds.SOURCE_URL:
            return xml(*routine, off_hour)
        return xml(*routine, special, off_hour)

    now = HOUR + timedelta(minutes=4)
    with patch("app.download", side_effect=download):
        collector.collect_metar_clouds(store, now)
        early = metar_clouds.current_hourly_view(store.read_json("live/metar-current.json"), now)
        early_cloud = store.read_json(metar_clouds.LOOP_KEY)["history"][-1]
        assert any(station["station"] == "KFCM" for station in early_cloud["stations"])
        assert (early["history"][0]["hour"] == metar_clouds.iso(HOUR)) is has_routine
        assert early["nextCheckAt"] == metar_clouds.iso(HOUR + timedelta(minutes=5))
        now = HOUR + timedelta(minutes=5)
        starting = metar_clouds.current_hourly_view(store.read_json("live/metar-current.json"), now)
        if not has_routine:
            assert starting["nextCheckAt"] == metar_clouds.iso(now + timedelta(seconds=15))
        collector.collect_metar_clouds(store, now)
    cloud = store.read_json(metar_clouds.LOOP_KEY)["history"][-1]
    chosen = next(station for station in cloud["stations"] if station["station"] == "KFCM")
    assert chosen["reportType"] == ("METAR" if has_routine else "SPECI")
    assert chosen["time"] == metar_clouds.iso(HOUR - timedelta(minutes=7 if has_routine else 3))
    if not has_routine:
        assert chosen["layers"][0]["baseFtAGL"] == 1600
    after = metar_clouds.current_hourly_view(store.read_json("live/metar-current.json"), now)
    assert after["history"][0]["hour"] == metar_clouds.iso(HOUR)
    assert after["history"][0]["wind"]["speedKnots"] == (10 if has_routine else 11.3)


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


def test_clouds_stage_routine_55_then_freeze_at_02_and_prefer_53():
    store = Store()
    reports = [xml_report(HOUR - timedelta(hours=i, minutes=5), f"K{j:03}")
               for i in range(1, 5) for j in range(30)]
    prior = metar_clouds.snapshot(metar_clouds.parse_reports(xml(*reports), HOUR), HOUR - timedelta(hours=1))
    store.write_json("live/metar-clouds.json", prior)
    first = xml_report(HOUR - timedelta(minutes=5), "K001")
    late = [xml_report(HOUR - timedelta(minutes=7), "K001"),
            xml_report(HOUR - timedelta(minutes=6), "K002")]
    too_late = xml_report(HOUR - timedelta(minutes=7), "K003")
    with patch("app.download", side_effect=[xml(first),xml(),xml(*late),xml(),xml(too_late),xml()]), \
         patch("metar_history.fetch_history") as archive:
        collector.collect_metar_clouds(store, HOUR)
        frame = store.read_json(metar_clouds.LOOP_KEY)["history"][-1]
        assert frame["hour"] == metar_clouds.iso(HOUR - timedelta(hours=1))
        collector.collect_metar_clouds(store, HOUR+timedelta(minutes=2))
        frame = store.read_json(metar_clouds.LOOP_KEY)["history"][-1]
        assert frame["hour"] == metar_clouds.iso(HOUR)
        assert [(s["station"], s["time"][14:16]) for s in frame["stations"]] == [("K001", "53"), ("K002", "54")]
        collector.collect_metar_clouds(store, HOUR+timedelta(minutes=4))
        assert store.read_json(metar_clouds.LOOP_KEY)["history"][-1] == frame
        assert "K003" in [r["station"] for r in store.read_json("live/metar-clouds.json")["stations"]]
        archive.assert_not_called()


def test_cloud_window_carries_early_reports_to_freeze_without_affecting_current():
    def obs(offset, station):
        return metar_clouds.parse_reports(xml(xml_report(HOUR+timedelta(minutes=offset), station)),
                                          HOUR+timedelta(minutes=2))[0]
    build = metar_clouds.cloud_frames
    early = [obs(-21,"K039"), obs(-20,"K040"), obs(-13,"K047")]
    staged = build({}, early, HOUR-timedelta(minutes=10))
    assert not staged[-1]["frozen"]
    reports = [obs(-1,"K059"), obs(0,"K000"), obs(1,"K101"), obs(-7,"KLAT")]
    reports[-1]["receiptTime"] = metar_clouds.iso(HOUR+timedelta(minutes=3))
    saved = build({"cloudFrames":staged}, reports, HOUR+timedelta(minutes=2, seconds=4))
    assert saved[-1]["frozen"]
    assert [s["station"] for s in saved[-1]["stations"]] == ["K040","K047","K059"]
    assert build({"cloudFrames":saved}, [obs(-7,"K999")], HOUR+timedelta(minutes=5)) == saved
    assert not metar_clouds.snapshot(early,HOUR)["stations"]
    following = build({"cloudFrames":saved}, [obs(-7,"K999")], HOUR+timedelta(hours=1,minutes=2))
    assert saved[-1] in following
