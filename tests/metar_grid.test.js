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
const [center] = findPoint(estimateLoop(historyOf(metroAirports)), 'AVG-METRO');
const radians = Math.PI / 180;
function destination(point, heading, miles) {
  const lat = point.lat * radians, lon = point.lon * radians;
  const arc = miles / 3958.76, angle = heading * radians;
  const targetLat = Math.asin(Math.sin(lat) * Math.cos(arc) + Math.cos(lat) * Math.sin(arc) * Math.cos(angle));
  const targetLon = lon + Math.atan2(Math.sin(angle) * Math.sin(arc) * Math.cos(lat),
    Math.cos(arc) - Math.sin(lat) * Math.sin(targetLat));
  return {lat: targetLat / radians, lon: targetLon / radians};
}
function around(point, id, heading, miles, tempF) {
  const {lat, lon} = destination(point, heading, miles);
  return airport(id, lat, lon, tempF, 90);
}
const firstRing = ['AVG-1,0', 'AVG--1,0', 'AVG-0,1', 'AVG--1,1', 'AVG-0,-1', 'AVG--1,-1'];
const ringAirports = [90, 270, 30, 330, 150, 210].flatMap((heading, i) => {
  const point = destination(center, heading, 45);
  return [30, 150, 270].map((angle, j) => around(point, `K${i}${j}A`, angle, 8 + 5 * j, 40 + j));
});
const history = historyOf([...metroAirports, ...ringAirports]);
const initial = estimateLoop(history);
const [east] = findPoint(initial, 'AVG-1,0');
const [northEast] = findPoint(initial, 'AVG-0,1');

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

const weightedAirports = [
  around(east, 'KNEA', 30, 5, 30),
  around(east, 'KSEA', 150, 10, 45),
  around(east, 'KWST', 270, 15, 60),
  around(east, 'KGAP', 270, 3, 99),
  {...around(east, 'KSPE', 270, 2, 99), reportType: 'SPECI'},
];
const eastSeries = findPoint(estimateLoop(historyOf(weightedAirports, 'KGAP')), 'AVG-1,0');
const expectedWeights = [1/5, 1/10, 1/15];
const total = expectedWeights.reduce((sum, weight) => sum + weight, 0);
for (const [i, point] of eastSeries.entries()) {
  assert.deepEqual(Array.from(point.contributors, source => source.station), ['KNEA', 'KSEA', 'KWST']);
  for (const [j, source] of point.contributors.entries()) nearly(source.weight, expectedWeights[j] / total);
  const weightedTemp = [30, 45, 60].reduce((sum, temp, j) => sum + (temp + i) * expectedWeights[j] / total, 0);
  nearly(point.tempF, weightedTemp);
  assert.equal(point.time, history[i].hour);
}

const eastCluster = [
  around(east, 'KEA1', 70, 8, 33),
  around(east, 'KEA2', 105, 9, 39),
  around(east, 'KEA3', 125, 12, 45),
];
const south = around(east, 'KSTH', 190, 13, 52);
const west = around(east, 'KWST', 310, 22, 55);
const fartherWest = around(east, 'KFRW', 310, 56, 55);
const tooFarWest = around(east, 'KOUT', 310, 95, 55);
const blendAtEast = (stations, omitted) => findPoint(estimateLoop(historyOf(stations, omitted)), 'AVG-1,0');
const sourcesAtEast = stations =>
  Array.from(blendAtEast(stations)[0].contributors, source => source.station);
assert.deepEqual(sourcesAtEast([...eastCluster, south, west]), ['KEA1', 'KSTH', 'KWST'],
  'Favor even angles around the point over three nearer east-side airports');
assert.deepEqual(sourcesAtEast([...eastCluster, south, fartherWest]), ['KEA1', 'KSTH', 'KFRW'],
  'Look farther than one grid step when necessary to surround the point');
assert.equal(blendAtEast(eastCluster), undefined, 'Skip points with reports only to the east');
assert.equal(blendAtEast([...eastCluster, south, west], 'KWST'), undefined,
  'A station with a missing report cannot complete the four-hour triangle');
assert.equal(blendAtEast([...eastCluster, south, tooFarWest]), undefined,
  'Skip a point when no nearby triangle surrounds it');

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
  assert.ok(clouds.marker('KMSP') && clouds.marker('K00A') && !clouds.marker('AVG-METRO'));
  console.log('METAR grid passed: 45-mile triangular spacing, surrounding and inverse-distance source selection, steady plots, and separate CLOUDS.');
})().catch(error => { console.error(error); process.exitCode = 1; });
