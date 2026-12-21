from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import eccodes
import app
import nbm
from test_realtime import MemoryStore

RUN = datetime(2026, 12, 21, tzinfo=timezone.utc)
VALUES = dict(TMP=30, TMIN=22, TMAX=44, SKY=50, WIND=7,
              WDIR=270, GUST=18, P01=10, P06=25, P12=40, phase=None,
              APCP1=0, APCP6=0, ASNOW1=0, ASNOW6=0)


def sample(run):
    return dict(initializedAt=nbm.iso(run), checkedAt=nbm.iso(run),
                points={lead: {k: VALUES[k] for k in keys}
                        for lead, keys in nbm.plan(run).items()})


def test_single_hopkins_cell():
    assert eccodes.codes_get_api_version()
    geometry = (2345, 1597, 80, 19.229, 233.7234, 25., 25., 265., 2539.703, 2539.703, 6371200.)
    # Independently checked with codes_grib_find_nearest on the CONUS grid.
    assert nbm.grid_cell(geometry) == 2336961
    assert (nbm.LATITUDE, nbm.LONGITUDE) == (44.9244, -93.414)


def test_seven_days_seven_nights_for_every_run_and_rollover():
    for month in (6, 12):
        for hour in range(24):
            run = RUN.replace(hour=hour, month=month)
            snapshot = sample(run)
            for minutes in (0, 45, 60, 119, 180):
                now = run + timedelta(minutes=minutes)
                data = nbm.forecast(snapshot, now)
                assert data['initializedAt'] == nbm.iso(run)
                periods = data['periods']
                assert len(periods) == 14
                assert sum(p['isDaytime'] for p in periods) == 7
                assert periods[0]['startTime'] <= nbm.iso(now) < periods[0]['endTime']
                assert all(a['endTime'] == b['startTime'] and a['isDaytime'] != b['isDaytime']
                           for a, b in zip(periods, periods[1:]))
                assert 'Ceiling' not in periods[-1]['detailedForecast']
                assert periods[-1]['temperature'] == (44 if periods[-1]['isDaytime'] else 22)


def test_changes_in_sky_and_precipitation():
    data = sample(RUN)
    data['points']['15'].update(SKY=5, CIG=5100)
    data['points']['21'].update(SKY=75, CIG=890)
    data['points']['24'].update(P06=65, P12=72, ASNOW6=1.3, phase='snow')
    rows = nbm.forecast(data, RUN)['periods']
    assert rows[0]['name'] == 'Tonight'
    assert rows[1]['name'] == 'Monday'
    text = rows[1]['detailedForecast']
    assert 'Sunny in the morning, then mostly cloudy in the afternoon.' in text
    assert all(' ft' not in p['detailedForecast'] for p in rows)
    assert '70% chance of snow, mainly in the afternoon. Snowfall about 1.3 in.' in text
    assert 'layer' not in rows[7]['detailedForecast']
    assert nbm.forecast(data, RUN + 12*nbm.HOUR)['periods'][0]['name'] == 'Today'


def test_index_selects_only_deterministic_fields_and_correct_probabilities():
    raw = (b'1:0:d=2026122100:TCDC:surface:12 hour fcst:\n'
           b'2:200:d=2026122100:TCDC:surface:12 hour fcst:ens std dev\n'
           b'3:500:d=2026122100:APCP:surface:0-12 hour acc fcst:prob >0.254:\n'
           b'4:600:d=2026122100:APCP:surface:0-12 hour acc fcst:prob >2.54:\n')
    assert nbm.inventory(raw, RUN, 12) == {'SKY':(0,199),'P12':(500,599)}


def test_resume_and_publish_one_complete_run():
    store = MemoryStore()
    store.write_json(nbm.KEY, sample(RUN - nbm.HOUR))
    def fetch(run, lead, keys, row, deadline):
        if lead == 3 and 'SKY' not in row:
            row['SKY'] = VALUES['SKY']
            raise TimeoutError()
        row.update({k: VALUES[k] for k in keys})

    with patch('nbm.read', return_value=b'idx'), patch('nbm.get_point', side_effect=fetch) as get:
        nbm.collect(store, RUN)
        assert store.read_json(nbm.KEY)['initializedAt'] == nbm.iso(RUN-nbm.HOUR)
        assert store.read_json(nbm.PENDING)['points']['3'] == {'SKY':50}
        get.reset_mock()
        nbm.collect(store, RUN)
        assert store.read_json(nbm.KEY)['initializedAt'] == nbm.iso(RUN)
        nbm.collect(store, RUN)
        assert get.call_count == 1
    with patch('app.get_store',return_value=store), patch('app.utcnow',return_value=RUN), patch.dict(app._cache, {}):
        response = app.app.test_client().get('/api/nbm')
        assert response.status_code == 200
        assert len(response.json['periods']) == 14
        assert response.json['point']['name'] == 'Hopkins, MN'


def test_sky_uses_only_cloud_cover_even_for_old_snapshots():
    a, b = [dict(SKY=73, CIG=9500)], [dict(SKY=72, CIG=1000)]
    assert nbm.sky_text(a+b, a, b, False) == 'Mostly cloudy.'
    assert nbm.sky_text([dict(SKY=50, BASE=25000)], [], [], True) == 'Partly cloudy.'
    assert nbm.sky_text([dict(SKY=96, CIG=900)], [], [], True) == 'Cloudy.'
    clear = [dict(SKY=0)]
    assert nbm.sky_text(a+clear, a, clear, False) == 'Mostly cloudy in the evening, then clear overnight.'
    assert all(not set(keys) & {'CIG','BASE'} for keys in nbm.plan(RUN).values())


def test_speeds_and_gust_timing():
    first, second = [dict(WDIR=120, WIND=4, GUST=8)], [dict(WDIR=120, WIND=13, GUST=28)]
    assert nbm.wind_text(first+second, first, second, True) == (
        'SE winds increase from 4 mph in the morning to 13 mph in the afternoon, gusting to 28 mph.')
    assert 'ease from 13 mph in the evening to 4 mph overnight. Gusts up to 28 mph in the evening.' in (
        nbm.wind_text(first+second, second, first, False))
    second[0]['WDIR'] = 290
    assert 'becoming W at 13 mph in the afternoon' in nbm.wind_text(first+second, first, second, True)


def test_accumulations_and_chance_rounding():
    a = dict(P06=40, APCP6=0.10, ASNOW6=0, phase='rain')
    b = dict(P06=40, P12=47, APCP6=0.13, ASNOW6=0, phase='rain')
    pts = {RUN + 6*nbm.HOUR: a, RUN + 12*nbm.HOUR: b}
    def text():
        return nbm.precip_text(pts, RUN, RUN, False)
    assert text() == '50% chance of rain. Rainfall about 0.23 in.'
    for raw, want in [(5,10), (21,20), (25,30), (72,70), (79,80), (96,100)]:
        b['P12'] = raw
        assert text().startswith(f'{want}%')
    b.update(P12=79, APCP6=0.16, ASNOW6=1.26, phase='snow')
    assert 'rain or snow' in text() and 'Rainfall about 0.10 in.' in text()
    a.update(APCP6=0.17, ASNOW6=1.61, phase='snow')
    assert text() == '80% chance of snow. Snowfall about 2.9 in.'
    a['phase'] = 'rain'
    assert 'Liquid equivalent about 0.33 in.' in text() and 'Rainfall' not in text()
    a['ASNOW6'] = None
    assert 'Snowfall' not in text()


def test_current_amounts_use_remaining_nonoverlapping_windows():
    pts = {RUN+i*nbm.HOUR:dict(APCP1=0.01, ASNOW1=0, P01=10, phase='rain') for i in range(1,13)}
    pts[RUN+6*nbm.HOUR].update(APCP6=0.06, ASNOW6=0, P06=21)
    pts[RUN+12*nbm.HOUR].update(APCP6=0.06, ASNOW6=0, P06=50, P12=63)
    for hour in (0,1,5,6,7,11):
        now = RUN+hour*nbm.HOUR+timedelta(minutes=30)
        assert f'Rainfall about {(12-hour)/100:.2f} in.' in nbm.precip_text(pts, RUN, now, False)


def test_amount_fields_select_and_convert_units():
    raw = (b'1:0:d=2026122100:APCP:surface:6-12 hour acc fcst:\n'
           b'2:30:d=2026122100:ASNOW:surface:6-12 hour acc fcst:\n'
           b'3:50:d=2026122100:ASNOW:surface:6-12 hour acc fcst:90% level\n'
           b'4:60:d=2026122100:PTYPE:surface:12 hour fcst:prob >=5 <7:prob fcst 1/1\n'
           b'5:90:d=2026122100:APCP:surface:11-12 hour acc fcst:\n')
    result = {}
    with patch('nbm.read',return_value=raw), patch('nbm.decode',side_effect=[2.54,0.0254,35]):
        nbm.get_point(RUN,12,['APCP6','ASNOW6','phase'],result,float('inf'))
    assert result == {'APCP6': 0.1, 'ASNOW6': 1.0, 'phase':'snow'}


def test_even_hopkins_hours_in_winter_and_summer():
    for month, offset in [(12, 6), (6, 5)]:
        midnight = RUN.replace(month=month, hour=offset)
        runs = [midnight + i*nbm.HOUR for i in range(24)]
        assert [i for i, run in enumerate(runs) if nbm.even_hour(run)] == list(range(0, 24, 2))
        for run in runs[::2]:
            assert nbm.next_run(run) == run + 2*nbm.HOUR
            store = MemoryStore()
            store.write_json(nbm.KEY, sample(run))
            with patch('nbm.read') as read:
                nbm.collect(store, run + timedelta(hours=1, minutes=59))
                read.assert_not_called()


def test_dst_transitions_keep_even_local_hours():
    for midnight, expected in [(datetime(2026, 3, 8, 6, tzinfo=timezone.utc), 4),
                               (datetime(2026, 11, 1, 5, tzinfo=timezone.utc), 2)]:
        after = nbm.next_run(midnight)
        assert after == midnight + 3*nbm.HOUR
        assert after.astimezone(nbm.CENTRAL).hour == expected
        assert nbm.forecast(sample(midnight), after)['staleAt'] == nbm.iso(after + 2*nbm.HOUR)


def test_late_six_am_and_pm_cycles_skip_odd_hours_and_hold_existing_forecast():
    for run in (RUN, RUN + 12*nbm.HOUR):
        store = MemoryStore()
        prior = sample(run - 2*nbm.HOUR)
        store.write_json(nbm.KEY, prior)
        store.write_json(nbm.PENDING, sample(run - nbm.HOUR))
        now = run + timedelta(hours=1, minutes=8)
        missing = nbm.requests.Response()
        missing.status_code = 404
        with patch('nbm.read', side_effect=nbm.requests.HTTPError(response=missing)) as read:
            nbm.collect(store, now)
            read.assert_called_once_with(nbm.url(run, 180) + '.idx')
        assert store.read_json(nbm.KEY) == prior
        assert not nbm.forecast(prior, now)['stale']
        assert nbm.forecast(prior, run + 2*nbm.HOUR)['stale']
        def fetch(cycle, lead, keys, row, deadline):
            assert cycle == run
            row.update({k: VALUES[k] for k in keys})
        with patch('nbm.read', return_value=b'idx') as read, patch('nbm.get_point', side_effect=fetch):
            nbm.collect(store, now)
            read.assert_called_once_with(nbm.url(run, 180) + '.idx')
        assert store.read_json(nbm.KEY)['initializedAt'] == nbm.iso(run)


def test_cold_start_falls_back_only_to_prior_even_cycle():
    store = MemoryStore()
    missing = nbm.requests.Response()
    missing.status_code = 404
    prior = RUN - 2*nbm.HOUR
    def fetch(cycle, lead, keys, row, deadline):
        assert cycle == prior
        row.update({k: VALUES[k] for k in keys})
    with patch('nbm.read', side_effect=[nbm.requests.HTTPError(response=missing), b'idx']) as read, \
            patch('nbm.get_point', side_effect=fetch):
        nbm.collect(store, RUN + timedelta(minutes=6))
        assert [call.args[0] for call in read.call_args_list] == [
            nbm.url(RUN, 180)+'.idx', nbm.url(prior, 170)+'.idx']
    assert store.read_json(nbm.KEY)['initializedAt'] == nbm.iso(prior)


def test_api_does_not_return_an_odd_hour_snapshot():
    store = MemoryStore()
    store.write_json(nbm.KEY, sample(RUN - nbm.HOUR))
    with patch('app.get_store', return_value=store), patch('app.utcnow', return_value=RUN), patch.object(app, '_cache', {}):
        assert app.app.test_client().get('/api/nbm').status_code == 503
