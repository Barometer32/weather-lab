"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const viewer = require("./metro_viewer");

const context = {window: {}};
vm.runInNewContext(fs.readFileSync("static/exp-plots.js", "utf8"), context);
const {plots} = context.window.WeatherExpPlots;
const airport = (station, lat, lon, tempF, direction) => ({
  station, lat, lon, tempF, dewpointF: tempF - 5, reportType: "METAR",
  wind: {speedMph: 10, direction},
});
const stations = [
  airport("KFCM", 44.8, -93.5, 30, 350),
  airport("KMIC", 45.1, -93.4, 39, 0),
  airport("KMSP", 44.9, -93.2, 51, 10),
  airport("KSTP", 45, -92.8, 54, 90),
  airport("KABC", 44.4, -93.4, 42, 90),
  airport("KXYZ", 44.4, -93.4, 40, 270),
];
const frame = {hour: "2026-12-07T16:00:00Z", stations};
const group = plots(frame);
assert.equal(group[0].station, "KFCM/KMIC/KMSP");
assert.equal(group[0].tempF, 40);
assert.equal(group[0].dewpointF, 35);
assert.ok(Math.abs(group[0].lat - (44.8 + 45.1 + 44.9) / 3) < 1e-10);
assert.ok(Math.abs(group[0].lon - (-93.5 - 93.4 - 93.2) / 3) < 1e-10);
assert.ok(Math.min(group[0].wind.direction, 360-group[0].wind.direction) < 1e-10);
assert.deepEqual([...new Set(group.flatMap(plot => [...plot.contributors]))].sort(), stations.map(site => site.station).sort());
assert.equal(new Set(group.map(plot => plot.station)).size, group.length);
assert.ok(group.every(plot => new Set(plot.contributors).size === 3));
assert.ok(plots({...frame, stations: stations.slice(0, 2)}).length === 0);
assert.ok(plots({...frame, stations: stations.filter(site => site.station !== "KMIC")})
  .every(plot => !plot.contributors.includes("KMIC")));

(async () => {
  const history = Array.from({length: 4}, (_, i) => ({
    hour: new Date(Date.UTC(2026, 11, 7, 13 + i)).toISOString(),
    stations: stations.map(site => ({...site, tempF: site.tempF + i})),
  }));
  const map = viewer({history}, {width: 1500, height: 1100, zoom: 9});
  await map.mode("exp");
  const pin = () => map.marker("KFCM/KMIC/KMSP");
  assert.equal(pin().popup.children[2].textContent, "KFCM · KMIC · KMSP · equal weights");
  assert.equal(pin().popup.children[3].textContent, "Temperature: 43.0°F");
  map.frame(0, "exp");
  assert.equal(pin().popup.children[3].textContent, "Temperature: 40.0°F");
  assert.deepEqual(map.reads, ["/api/station-plots?view=loop"]);
})().catch(error => { console.error(error); process.exitCode = 1; });
