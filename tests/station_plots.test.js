'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const viewer = require('./metro_viewer');

const context = {window: {}};
vm.runInNewContext(fs.readFileSync('static/metar-grid-averages.js', 'utf8'), context);
const grid = context.window.WeatherMetarGrid;
const metroId = 'KMSP/KFCM/KMIC';
const center = [44.92653333333333, -93.35096666666668];
const east = [44.92361613596101, -92.53331638484369];
const radians = Math.PI / 180;
const airport = (station, [lat, lon], tempF, wind = {speedMph: 6, direction: 270}) => ({
  station, lat, lon, tempF, dewpointF: tempF - 5, reportType: 'METAR',
  wind, layers: [{cover: 'BKN', baseFtAGL: 2000}],
});
function offset([lat, lon], angle, miles) {
  return [lat + miles * Math.cos(angle * radians) / 69.09,
    lon + miles * Math.sin(angle * radians) / (69.09 * Math.cos(lat * radians))];
}
function distance(a, b) {
  const dLat = (b.lat - a.lat) * radians, dLon = (b.lon - a.lon) * radians;
  const haversine = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * radians)
    * Math.cos(b.lat * radians) * Math.sin(dLon / 2) ** 2;
  return 2 * 3958.76 * Math.asin(Math.sqrt(haversine));
}
const metro = [
  airport('KMSP', [44.8852, -93.2313], 30),
  airport('KFCM', [44.8321, -93.4705], 36),
  airport('KMIC', [45.0623, -93.3511], 33),
];
const easternAirports = [
  airport('KAAA', offset(east, 90, 8), 80, {speedMph: 12, variable: true}),
  airport('KBBB', offset(east, 30, 9), 50),
  airport('KCCC', offset(east, 145, 10), 95),
  airport('KDDD', offset(east, 265, 14), 41),
  {...airport('KSPC', offset(east, 265, 2), 92), reportType: 'SPECI'},
  airport('KFAR', offset(east, 270, 70), 52),
  airport('K21D', offset(east, 265, 3), 95),
];
const bounds = [[44.3, -94.3], [45.6, -92.4]];
const hours = stations => Array.from({length: 4}, (_, i) => ({
  hour: new Date(Date.UTC(2026, 11, 8, 15 + i)).toISOString(), stations,
}));
const currentRows = history => history.map(({hour}, i) => ({
  hour, available: true, tempF: 33.4 + i, dewpointF: 28.4 + i, wind: {speedMph: 3, direction: null},
}));
function at(history, station, current) {
  return grid.sites(history, bounds, current).find(group => group.some(point => point?.station === station));
}
function checkWeights(plot, stations) {
  assert.equal(plot.sources.length, 3);
  const sum = plot.sources.reduce((n, item) => n + 1 / item.distance, 0);
  for (const source of plot.sources) {
    const station = stations.find(s => s.station === source.id);
    assert.ok(Math.abs(source.distance - distance(plot, station)) < 1e-7);
    assert.ok(Math.abs(source.weight - 1 / source.distance / sum) < 1e-10);
  }
  const expected = plot.sources.reduce((n, source) => n + source.weight * stations.find(s => s.station === source.id).tempF, 0);
  assert.ok(Math.abs(plot.tempF - expected) < 1e-9);
  assert.ok(Math.abs(plot.dewpointF - (expected - 5)) < 1e-9);
}

(async () => {
  const stations = [...metro, ...easternAirports];
  const history = hours(stations);
  const averages = currentRows(history);
  const anchor = at(history, metroId, averages)[0];
  assert.deepEqual([anchor.lat, anchor.lon], center);
  assert.deepEqual(anchor.sources.map(item => item.id).join('/'), metroId);
  assert.ok(anchor.sources.every(source => source.weight === 1 / 3));
  assert.equal(anchor.tempF, averages[0].tempF);
  assert.equal(anchor.dewpointF, averages[0].dewpointF);
  assert.deepEqual(anchor.wind, averages[0].wind);

  const eastSite = at(history, 'grid-0-1')[0];
  assert.equal(eastSite.coverage, 'surrounding');
  assert.equal(eastSite.sources.map(item => item.id).join('/'), 'KAAA/KBBB/KDDD',
    'A farther opposite airport wins over the closest three on one side');
  checkWeights(eastSite, stations);
  assert.equal(eastSite.wind.direction, 270, 'Variable wind contributes speed but has no bearing');
  assert.ok(Math.abs(eastSite.wind.speedMph - (6 + 6 * eastSite.sources[0].weight)) < 1e-10);

  const onlyEast = [5, 90, 175].map((angle, i) => airport('E' + i, offset(east, angle, 8 + i), 50));
  assert.equal(at(hours(onlyEast), 'grid-0-1'), undefined, 'Leave a one-sided cell empty even with three nearby airports');
  const opposing = [10, 20, 212].map((angle, i) => airport('Q' + i, offset(east, angle, 8 + i), 50));
  assert.equal(at(hours(opposing), 'grid-0-1'), undefined, 'Do not extrapolate outside the station triangle');
  const distant = [...onlyEast, airport('Q2', offset(east, 265, 65), 50)];
  assert.equal(at(hours(distant), 'grid-0-1'), undefined, 'Distant stations cannot fill in for missing nearby coverage');

  const ringStations = [30, 90, 150, 210, 270, 330].flatMap((angle, i) => {
    const cell = offset(center, angle, 40);
    return [30, 150, 270].map((bearing, j) => airport('R' + i + j, offset(cell, bearing, 7), 31 + i));
  });
  const ringHistory = hours([...metro, ...ringStations]);
  const neighbors = Array.from(grid.sites(ringHistory, bounds, currentRows(ringHistory)).slice(0, 7), group => group[0]);
  assert.equal(neighbors.length, 7);
  for (const neighbor of neighbors.slice(1)) {
    assert.ok(Math.abs(distance(neighbors[0], neighbor) - 40) < 1e-6);
    assert.equal(neighbor.coverage, 'surrounding');
    const sideDistances = neighbors.slice(1).filter(next => next !== neighbor).map(next => distance(neighbor, next));
    assert.equal(sideDistances.filter(miles => Math.abs(miles - 40) < .01).length, 2,
      'Adjacent staggered rows keep the same 40-mile spacing');
  }

  const current = {history: currentRows(ringHistory)};
  const onMap = viewer({history: ringHistory, bounds}, {width: 1800, height: 1300, zoom: 9, center, current});
  await onMap.mode('metar');
  const ids = onMap.ids();
  assert.ok(ids.includes(metroId) && ids.includes('grid-0-1'));
  assert.ok(ids.every(id => id === metroId || id.startsWith('grid-')));
  assert.match(onMap.marker('grid-0-1').popup.children[6].children[0].textContent, / · [\d.]+ mi · [\d.]+%$/);
  for (let i = 0; i < 4; i++) {
    onMap.frame(i, 'metar');
    assert.deepEqual(onMap.ids(), ids, 'The grid stays fixed through hourly playback');
    const popup = onMap.marker(metroId).popup;
    assert.equal(popup.children[2].textContent, `Temperature: ${33 + i}°F`);
    assert.equal(popup.children[4].textContent, 'Wind: CALM');
    assert.doesNotMatch(onMap.marker(metroId).icon.html, /class="wind-barb"/);
    assert.ok(popup.children[6].children.every(row => row.textContent.endsWith('33.3%')));
  }
  onMap.adoptCurrent({history: current.history.map((row, i) => i === 2 ? {...row, available: false} : row)});
  onMap.frame(2, 'metar');
  assert.equal(onMap.marker(metroId), undefined, 'A missing CURRENT hour is also missing on the anchor');
  assert.ok(onMap.marker('grid-0-1'), 'Other supported points remain visible');
  onMap.adoptCurrent(current);
  assert.ok(onMap.marker(metroId), 'A completed CURRENT hour appears without another map download');

  const clouds = viewer({history, bounds}, {width: 1800, height: 1300, zoom: 9, center});
  await clouds.load();
  assert.ok(clouds.marker('KMSP') && clouds.marker('K21D'));
  assert.equal(clouds.marker(metroId), undefined, 'The cloud map shows individual airport reports');

  console.log('METAR grid passed: fixed 40-mile spacing, three nearby airports, geographic coverage, weighted wind, and four-hour playback.');
})().catch(error => { console.error(error); process.exitCode = 1; });
