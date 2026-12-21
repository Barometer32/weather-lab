from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import eccodes
import app
import nbm
from test_realtime import MemoryStore

RUN = datetime(2026, 12, 21, tzinfo=timezone.utc)
VALUES = dict(TMP=30, TMIN=22, TMAX=44, SKY=50, CIG=1900, WIND=7,
              WDIR=270, GUST=18, P01=10, P06=25, P12=40, BASE=None, phase=None,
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


def test_changes_and_cloud_level_limits():
    data = sample(RUN)
    data['points']['15'].update(SKY=5, CIG=5100)
    data['points']['21'].update(SKY=75, CIG=890)
    data['points']['24'].update(P06=65, P12=72, ASNOW6=1.3, phase='snow')
    rows = nbm.forecast(data, RUN)['periods']
    assert rows[0]['name'] == 'Tonight'
    assert rows[1]['name'] == 'Monday'
    text = rows[1]['detailedForecast']
    assert 'Sunny in the morning, then mostly cloudy with a low layer in the afternoon.' in text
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


def test_cloud_levels_without_numeric_heights():
    for feet, level in ((6499, "low"), (6500, "mid-level"), (20000, "mid-level"), (20001, "high")):
        assert nbm.layer([dict(SKY=80, CIG=feet, BASE=500)]) == level
        assert nbm.layer([dict(SKY=65, CIG=None, BASE=feet)]) == level
    a, b = [dict(SKY=73, CIG=9500)], [dict(SKY=72, CIG=1000)]
    assert nbm.sky_text(a+b, a, b, False) == 'Mostly cloudy with mid-level clouds in the evening and low clouds overnight.'
    assert nbm.sky_text([dict(SKY=80)], [], [], True) == 'Mostly cloudy.'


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
