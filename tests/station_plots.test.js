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
  const visible = ['KFCM', 'KMIC', 'KMSP', 'KWES'];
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
  assert.ok(['KFCM', 'KMIC'].some(id => !map.marker(id)), 'Tight zoom does not force overlapping metro plots');
  const closer = viewer({history}, {width: 2800, height: 2200, zoom: 12});
  await closer.mode('metar');
  assert.ok(closer.marker('KEAS') && closer.marker('KWES'), 'A neighboring plot appears when zoom clears the wind barb');
  const clouds = viewer({history}, {width: 1800, height: 1300, zoom: 11});
  await clouds.load();
  assert.ok(clouds.marker('KSGS') && clouds.marker('KSTP') && clouds.marker('KANE') && clouds.marker('KGAP'));
  // Wind directions from the Dec. 3 loop where Flying Cloud was hidden.
  const metroReports = [
    ['KFCM', [[20, 8.1], [60, 9.2], [70, 4.6], [30, 4.6]]],
    ['KMIC', [[20, 8.1], [40, 6.9], [60, 6.9], [40, 5.8]]],
    ['KMSP', [[50, 10.4], [40, 9.2], [80, 11.5], [60, 5.8]]],
  ];
  const screenshotHistory = history.map((frame, i) => ({
    ...frame,
    stations: metroReports.map(([id, observations]) => {
      const [direction, speedMph] = observations[i];
      return {...stations.find(station => station.station === id), wind: {direction, speedMph}};
    }),
  }));
  const metro = viewer({history: screenshotHistory},
    {width: 1495, height: 610, zoom: 8.25, center: [44.673, -93.536]});
  await metro.mode('metar');
  for (let i = 0; i < 4; i++) {
    metro.frame(i, 'metar');
    assert.deepEqual(metro.ids(), ['KFCM', 'KMIC', 'KMSP'], 'Flying Cloud fits in every hour at the screenshot zoom');
  }
  const regularIcon = metro.marker('KFCM').icon.html;
  metro.zoom(8.5);
  assert.equal(metro.marker('KFCM').icon.html, regularIcon, 'Zooming in preserves the full-size barb');
  assert.match(regularIcon, /data-mph="5"/, 'The barb retains its mph feathers');
  metro.zoom(8.25);
  assert.equal(metro.marker('KFCM').icon.html, regularIcon, 'The closer spacing keeps the full-size barb');
  metro.zoom(8);
  assert.ok(!metro.marker('KFCM') && metro.marker('KMSP'), 'A conflict farther down the shaft still hides the plot');

  console.log('METAR PLOTS passed: individual reports, metro priority, plot-only exclusions, and steady overlap filtering.');
})().catch(error => { console.error(error); process.exitCode = 1; });
