'use strict';
const assert = require('node:assert/strict');
const viewer = require('./metro_viewer');

const airport = (station, lat, lon, tempF, name = station) => ({
  station, name, lat, lon, tempF, dewpointF: tempF - 5, reportType: 'METAR',
  wind: {speedMph: 0}, layers: [{cover: 'BKN', baseFtAGL: 2000}],
});
const msp = airport('KMSP', 44.8852, -93.2313, 30, 'Minneapolis–St. Paul');
const stations = [
  {...msp, station: 'KAAA', tempF: 60},
  airport('KANE', 45.1450, -93.2110, 32),
  airport('KBRD', 45.1800, -93.0650, 43),
  airport('KWES', 45.1200, -93.1000, 48),
  airport('KEAS', 45.1200, -93.1000 + 34 * 360 / (256 * 2 ** 11), 52),
  airport('KFCM', 44.8321, -93.4705, 36),
  airport('KGAP', 44.7600, -93.1030, 42),
  airport('KMIC', 45.0623, -93.3511, 33),
  msp,
  airport('KSGS', 44.8571, -93.0328, 35),
  airport('KSTP', 44.9345, -93.0600, 31),
];
// A single windy hour overlaps the eastern plot at zoom 11.
const history = Array.from({length: 4}, (_, i) => ({
  hour: new Date(Date.UTC(2026, 11, 3, 12 + i)).toISOString(),
  stations: stations.filter(station => i !== 1 || station.station !== 'KGAP')
    .map(station => ({
      ...station, tempF: station.tempF + i,
      reportType: station.station === 'KBRD' && i === 1 ? 'SPECI' : 'METAR',
      wind: station.station === 'KWES' && i === 1 ? {speedMph: 20, direction: 90} : station.wind,
    })),
}));

(async () => {
  const map = viewer({history}, {width: 1800, height: 1300, zoom: 11});
  await map.mode('metar');
  const visible = ['KMSP', 'KWES'];
  for (let i = 0; i < 4; i++) {
    map.frame(i, 'metar');
    assert.deepEqual(map.ids(), visible, 'Only complete, nonoverlapping station plots appear in every frame');
    const marker = map.marker('KMSP');
    assert.deepEqual(Array.from(marker.position), [msp.lat, msp.lon]);
    assert.equal(marker.popup.children[0].textContent, 'Minneapolis–St. Paul (KMSP)');
    assert.equal(marker.popup.children[2].textContent, `Temperature: ${(30 + i).toFixed(1)}°F`);
  }
  map.zoom(5);
  assert.ok(map.marker('KMSP') && !map.marker('KAAA'), 'KMSP wins a collision against an ordinary station');
  const closer = viewer({history}, {width: 2800, height: 2200, zoom: 12});
  await closer.mode('metar');
  assert.ok(closer.marker('KEAS') && closer.marker('KWES'), 'A neighboring plot appears when zoom clears the wind barb');
  const excluded = ['KFCM', 'KMIC', 'KSGS', 'KANE', 'KSTP'];
  for (const id of excluded) {
    assert.ok(!closer.marker(id), `${id} stays hidden when there is room for its plot`);
  }
  const clouds = viewer({history}, {width: 1800, height: 1300, zoom: 11});
  await clouds.load();
  for (const id of [...excluded, 'KMSP', 'KGAP']) {
    assert.ok(clouds.marker(id), `${id} is still on CLOUDS`);
  }
  console.log('METAR PLOTS passed: individual reports, metro priority, plot-only exclusions, and steady overlap filtering.');
})().catch(error => { console.error(error); process.exitCode = 1; });
