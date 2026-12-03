'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const viewer = require('./metro_viewer');

const sandbox = {window: {}};
vm.runInNewContext(fs.readFileSync('static/metar-grid.js', 'utf8'), sandbox);
const {estimateLoop} = sandbox.window.WeatherMetarGrid;
const airport = (station, lat, lon, tempF, direction) => ({
  station, lat, lon, tempF, dewpointF: tempF - 5, reportType: 'METAR', wind: {speedMph: 10, direction},
  layers: [{cover: 'BKN', baseFtAGL: 2000}],
});
const metroAirports = [
  airport('KMSP', 44.8852, -93.2313, 53, 350),
  airport('KFCM', 44.8321, -93.4705, 44, 0),
  airport('KMIC', 45.0623, -93.3511, 50, 10),
];
const historyOf = (stations, omitted = null) => Array.from({length: 4}, (_, i) => ({
  hour: new Date(Date.UTC(2026, 11, 3, 12 + i)).toISOString(),
  stations: stations.filter(s => i !== 1 || s.station !== omitted)
    .map(s => ({...s, tempF: s.tempF + i})),
}));
const findPoint = (grid, id) => grid.find(([point]) => point.station === id);
const initial = estimateLoop(historyOf(metroAirports));
const [center] = findPoint(initial, 'AVG-METRO');
const [east] = findPoint(initial, 'AVG-1,0');
const [northEast] = findPoint(initial, 'AVG-0,1');
const firstRing = ['AVG-1,0', 'AVG--1,0', 'AVG-0,1', 'AVG--1,1', 'AVG-0,-1', 'AVG--1,-1'];

const radians = Math.PI / 180;
function distance(a, b) {
  const angle = Math.sin((a.lat - b.lat) * radians / 2) ** 2
    + Math.cos(a.lat * radians) * Math.cos(b.lat * radians) * Math.sin((a.lon - b.lon) * radians / 2) ** 2;
  return 2 * 3958.76 * Math.asin(Math.sqrt(angle));
}
function nearly(actual, expected, tolerance = 1e-8) {
  assert.ok(Math.abs(actual - expected) < tolerance, `${actual} ≈ ${expected}`);
}
for (const id of firstRing) nearly(distance(center, findPoint(initial, id)[0]), 45);
nearly(distance(east, northEast), 45, .002);
assert.ok(northEast.lat > center.lat && northEast.lon > center.lon && northEast.lon < east.lon);
for (const source of center.contributors) {
  nearly(source.miles, center.contributors[0].miles);
  nearly(source.weight, 1 / 3);
}
nearly(center.tempF, 49);
nearly(center.dewpointF, 44);
nearly(center.wind.speedMph, 10 * (1 + 2 * Math.cos(10 * radians)) / 3);
nearly((center.wind.direction + 1) % 360, 1);

const eastAirports = [
  airport('KE01', east.lat, east.lon, 30, 90),
  airport('KE02', east.lat + .04, east.lon, 45, 90),
  airport('KE03', east.lat + .09, east.lon, 60, 90),
  airport('KE04', east.lat + .12, east.lon, 90, 90),
  airport('KGAP', east.lat, east.lon, 99, 90),
  {...airport('KSPE', east.lat, east.lon, 99, 90), reportType: 'SPECI'},
];
const history = historyOf([...metroAirports, ...eastAirports], 'KGAP');
const eastSeries = findPoint(estimateLoop(historyOf(eastAirports, 'KGAP')), 'AVG-1,0');
const expectedWeights = eastSeries[0].contributors.map(source => 1 / Math.max(1, source.miles));
const total = expectedWeights.reduce((sum, weight) => sum + weight, 0);
for (const [i, point] of eastSeries.entries()) {
  assert.deepEqual(Array.from(point.contributors, source => source.station), ['KE01', 'KE02', 'KE03']);
  assert.ok(point.contributors[0].weight > point.contributors[1].weight);
  const weightedTemp = [30, 45, 60].reduce((sum, temp, j) => sum + (temp + i) * expectedWeights[j] / total, 0);
  nearly(point.tempF, weightedTemp);
  assert.equal(point.time, history[i].hour);
}

const eastCluster = [
  airport('KNEA', east.lat + .05, east.lon + .08, 33, 90),
  airport('KSEA', east.lat - .05, east.lon + .14, 39, 90),
  airport('KNEB', east.lat + .04, east.lon + .19, 45, 90),
];
const west = airport('KWST', east.lat, east.lon - .30, 52, 90);
const farWest = airport('KFAR', east.lat, east.lon - 1.1, 62, 90);
const sourcesAtEast = (stations, omitted) =>
  Array.from(findPoint(estimateLoop(historyOf(stations, omitted)), 'AVG-1,0')[0].contributors, source => source.station);
assert.deepEqual(sourcesAtEast([...eastCluster, west, farWest]), ['KNEA', 'KSEA', 'KWST'],
  'Keep the nearest airport and use nearby stations on three sides when possible');
assert.deepEqual(sourcesAtEast([...eastCluster, farWest]), ['KNEA', 'KSEA', 'KNEB'],
  'Fall back to nearby stations when the opposite side has no local reporter');
assert.deepEqual(sourcesAtEast([...eastCluster, west, farWest], 'KWST'), ['KNEA', 'KSEA', 'KNEB'],
  'An incomplete opposite-side station is not used');

assert.ok(!findPoint(estimateLoop(historyOf([...metroAirports,
  airport('KE01', east.lat, east.lon, 30, 90)], 'KMIC')), 'AVG-METRO'));
assert.equal(estimateLoop(historyOf(metroAirports.slice(0, 2))).length, 0);

(async () => {
  const map = viewer({history}, {width: 1200, height: 800, zoom: 8});
  await map.mode('metar');
  const displayed = map.ids();
  assert.ok(displayed.includes('AVG-METRO'));
  assert.ok(firstRing.every(id => displayed.includes(id)));
  assert.ok(displayed.every(id => id.startsWith('AVG-')));
  const marker = map.marker('AVG-METRO');
  assert.equal(marker.popup.children[0].textContent, 'Twin Cities average');
  assert.match(marker.icon.html, /data-mph="10"/);
  assert.ok(marker.popup.children.some(line => /^KFCM · .* · 33\.3%$/.test(line.textContent)));
  for (let i = 0; i < 4; i++) {
    map.frame(i, 'metar');
    assert.deepEqual(map.ids(), displayed, 'A steady grid while scrubbing');
    assert.equal(marker.popup.children[2].textContent, `Temperature: ${(49 + i).toFixed(1)}°F`);
  }
  map.zoom(5);
  assert.ok(map.marker('AVG-METRO') && firstRing.some(id => !map.marker(id)));
  const clouds = viewer({history}, {width: 1200, height: 800, zoom: 8});
  await clouds.load();
  assert.ok(clouds.marker('KMSP') && clouds.marker('KGAP') && !clouds.marker('AVG-METRO'));
  console.log('METAR grid passed: 45-mile triangular spacing, directional source selection, steady plots, and separate CLOUDS.');
})().catch(error => { console.error(error); process.exitCode = 1; });
