'use strict';
const assert = require('node:assert/strict');
const viewer = require('./metro_viewer');

const airport = (station, lat, lon, tempF, name = station) => ({
  station, name, lat, lon, tempF, dewpointF: tempF - 5, reportType: 'METAR',
  wind: {speedMph: 0}, layers: [{cover: 'BKN', baseFtAGL: 2000}],
});
const msp = airport('KMSP', 44.8852, -93.2313, 30, 'Minneapolis–St. Paul');
const metroId = 'KMSP/KFCM/KMIC';
const midpoint = [(44.8852 + 44.8321 + 45.0623) / 3, (-93.2313 - 93.4705 - 93.3511) / 3];
const stations = [
  airport('KAAA', ...midpoint, 60),
  airport('KANE', 45.1450, -93.2110, 32),
  airport('KBRX', 45.1800, -93.0650, 43),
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
      reportType: station.station === 'KBRX' && i === 1 ? 'SPECI' : 'METAR',
      wind: station.station === 'KWES' && i === 1 ? {speedMph: 20, direction: 90} : station.wind,
    })),
}));

(async () => {
  const map = viewer({history}, {width: 1800, height: 1300, zoom: 11});
  await map.mode('metar');
  for (let i = 0; i < 4; i++) {
    map.frame(i, 'metar');
    assert.deepEqual(map.ids(), [metroId, 'KWES'], 'The midpoint and eligible individual sites appear across the loop');
    const marker = map.marker(metroId);
    assert.deepEqual(Array.from(marker.position), midpoint);
    assert.equal(marker.popup.children[0].textContent, 'Twin Cities average (KMSP/KFCM/KMIC)');
    assert.equal(marker.popup.children[2].textContent, `Temperature: ${(33 + i).toFixed(1)}°F`);
    assert.equal(marker.popup.children[3].textContent, 'Dewpoint: 28.0°F');
    assert.equal(map.marker('KWES').popup.children[0].textContent, 'KWES (KWES)');
  }
  map.zoom(5);
  assert.ok(map.marker(metroId) && !map.marker('KAAA'), 'The regional average wins a collision at the midpoint');
  const closer = viewer({history}, {width: 2800, height: 2200, zoom: 12});
  await closer.mode('metar');
  assert.ok(closer.marker('KEAS') && closer.marker('KWES'), 'A neighboring plot appears when zoom clears the wind barb');
  const clouds = viewer({history}, {width: 1800, height: 1300, zoom: 11});
  await clouds.load();
  assert.ok(clouds.marker('KSGS') && clouds.marker('KSTP') && clouds.marker('KANE') && clouds.marker('KGAP'));
  assert.ok(clouds.marker('KMSP') && clouds.marker('KFCM') && clouds.marker('KMIC'));
  assert.equal(clouds.marker(metroId), undefined);

  const incomplete = viewer({history: history.map((frame, i) => i === 1 ? {
    ...frame, stations: frame.stations.map(station => station.station === 'KMIC' ? {
      ...station, reportType: 'SPECI',
    } : station),
  } : frame)}, {width: 1800, height: 1300, zoom: 11});
  await incomplete.mode('metar');
  incomplete.frame(1, 'metar');
  assert.equal(incomplete.marker(metroId), undefined, 'A special observation cannot complete the routine average');
  assert.ok(incomplete.marker('KWES'), 'Other valid airport reports remain visible');
  incomplete.frame(2, 'metar');
  assert.ok(incomplete.marker(metroId), 'Other hours retain their three-report average');

  const calm = {speedMph: 0};
  const directions = (speeds, bearings) => speeds.map((speedMph, i) => ({speedMph, direction: bearings[i]}));
  const winds = [
    directions([10, 16, 10], [350, 0, 10]),
    [{speedMph: 12, variable: true}, ...directions([9, 6], [90, 90])],
    [calm, calm, calm],
    directions([9, 9, 9], [0, 120, 240]),
  ];
  const metroHistory = history.map((frame, i) => ({
    ...frame,
    stations: metroId.split('/').map((id, j) => ({
      ...frame.stations.find(station => station.station === id), wind: winds[i][j],
    })),
  }));
  const metro = viewer({history: metroHistory}, {width: 375, height: 560, zoom: 8.25});
  await metro.mode('metar');
  const expectedWind = ['12 mph from 0°', '9 mph · variable direction', '0 mph', '9 mph · variable direction'];
  for (let i = 0; i < 4; i++) {
    metro.frame(i, 'metar');
    assert.deepEqual(metro.ids(), [metroId], 'The midpoint is visible on a phone-sized map');
    assert.equal(metro.marker(metroId).popup.children[4].textContent, `Wind: ${expectedWind[i]}`);
  }

  const mankato = {...airport('KMKT', 44.2184, -93.9179, 50), wind: {speedMph: 10, direction: 350}};
  const cityReports = [
    airport('KAAA', mankato.lat, mankato.lon, 99),
    mankato,
    {...airport('KULM', 44.3227, -94.5024, 40), wind: {speedMph: 20, direction: 10}},
    {...airport('KACQ', 44.0702, -93.5535, 80), wind: {speedMph: 30, direction: 0}},
    airport('KRWF', 44.5483, -95.0804, 32),
    airport('KRST', 43.9040, -92.4921, 33),
    airport('KSTC', 45.5442, -94.0516, 37),
    airport('KDLH', 46.8435, -92.1866, 40),
    airport('KCBG', 45.5570, -93.2640, 39),
    airport('KMGG', 45.2354, -93.9896, 38),
    airport('KRNH', 45.1476, -92.5335, 41),
    airport('KLVN', 44.6252, -93.2273, 43),
    airport('K21D', 45.0002, -92.8549, 43),
    airport('KGYL', 44.7588, -94.0905, 38),
    airport('KRGK', 44.5926, -92.4844, 43),
    airport('KBDH', 45.1111, -95.1258, 41),
    airport('KBRD', 46.4021, -94.1273, 36),
  ];
  const cityHistory = history.map((frame, i) => ({
    ...frame,
    stations: cityReports.filter(row => i !== 2 || row.station !== 'KMKT')
      .map(row => i === 1 && row.station === 'KACQ' ? {...row, reportType: 'SPECI'} : row),
  }));
  const phone = {width: 375, height: 560, zoom: 7, center: [45.265, -93.79]};
  const cityMap = viewer({history: cityHistory}, phone);
  await cityMap.mode('metar');
  cityMap.frame(0, 'metar');
  for (const [id, name] of [['KMKT', 'Mankato'], ['KRWF', 'Redwood Falls'], ['KRST', 'Rochester'],
    ['KSTC', 'St. Cloud'], ['KDLH', 'Duluth'], ['KBDH', 'Willmar'], ['KBRD', 'Brainerd'],
    ['KCBG', 'Cambridge'], ['KMGG', 'Maple Lake'], ['KRNH', 'New Richmond'],
    ['KGYL', 'Glencoe'], ['KRGK', 'Red Wing']]) {
    assert.equal(cityMap.marker(id).popup.children[0].textContent, `${name} (${id})`);
  }
  const city = cityMap.marker('KMKT');
  assert.deepEqual(Array.from(city.position), [mankato.lat, mankato.lon]);
  assert.deepEqual(city.popup.children.slice(2, 5).map(child => child.textContent), [
    'Temperature: 50.0°F', 'Dewpoint: 45.0°F', 'Wind: 10 mph from 350°',
  ], 'Mankato displays its own report even when neighboring reports differ');
  assert.equal(cityMap.marker('KAAA'), undefined, 'Mankato takes priority at a collision');
  cityMap.frame(1, 'metar');
  assert.equal(cityMap.marker('KMKT').popup.children[2].textContent, 'Temperature: 50.0°F',
    'A neighboring special report cannot affect the individual city plot');
  cityMap.frame(2, 'metar');
  assert.equal(cityMap.marker('KMKT'), undefined, 'Neighbors cannot substitute for the city report');

  const zoomedMetro = viewer({history: cityHistory}, {width: 1000, height: 700, zoom: 10});
  await zoomedMetro.mode('metar');
  const cityClouds = viewer({history: cityHistory}, phone);
  await cityClouds.load();
  assert.equal(cityClouds.marker('KMKT').popup.children[2].textContent, 'Temperature: 50.0°F');
  for (const id of ['KLVN', 'K21D']) {
    assert.ok(zoomedMetro.inViewport(cityReports.find(report => report.station === id)));
    assert.equal(zoomedMetro.marker(id), undefined, `${id} stays off METAR PLOTS when zoomed in`);
    assert.ok(cityClouds.marker(id), `${id} is still available in CLOUDS`);
  }

  const fillerReports = [airport('KREG', 46.1, -92.65, 43), airport('KREH', 46.1, -92.65 + 60 * 360 / (256 * 2 ** 7), 44)];
  const filler = viewer({history: history.map(frame => ({...frame, stations: fillerReports}))}, phone);
  await filler.mode('metar');
  assert.deepEqual(filler.ids(), ['KREG'], 'Two filler plots 60 pixels apart are thinned');

  console.log('METAR PLOTS passed: hourly metro average, individual priority cities, and regional spacing.');
})().catch(error => { console.error(error); process.exitCode = 1; });
