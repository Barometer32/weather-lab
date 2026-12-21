from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import eccodes
import app
import nbm
from test_realtime import MemoryStore

RUN = datetime(2026, 12, 21, tzinfo=timezone.utc)
VALUES = dict(TMP=30, TMIN=22, TMAX=44, SKY=50, CIG=1900, WIND=7,
              WDIR=270, GUST=18, P01=10, P06=25, P12=40)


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


def test_changes_and_ceiling_limits():
    data = sample(RUN)
    data['points']['15'].update(SKY=5, CIG=5100)
    data['points']['21'].update(SKY=75, CIG=890)
    data['points']['24'].update(P06=65, P12=70, snow=True)
    rows = nbm.forecast(data, RUN)['periods']
    assert rows[0]['name'] == 'Tonight'
    assert rows[1]['name'] == 'Monday'
    text = rows[1]['detailedForecast']
    assert 'Sunny in the morning, then mostly cloudy in the afternoon.' in text
    assert '5,000 ft, lowering to 900 ft' in text
    assert '70% chance of precipitation, mainly in the afternoon. Snow possible.' in text
    assert 'Ceiling' not in rows[7]['detailedForecast']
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
