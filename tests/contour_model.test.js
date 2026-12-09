"use strict";
const assert = require("node:assert/strict");
require("../static/contour-model.js");
const {build} = globalThis.WeatherContourModel;

const bounds = [[44.2, -94.6], [45.8, -92.4]];
const station = (name, lat, lon, value, wind = {speedMph: 12, direction: 270}) => ({
  station: name, reportType: "METAR", lat, lon, tempF: value, dewpointF: value - 10, wind,
});
const ring = [0, 60, 120, 180, 240, 300].map((bearing, i) => {
  const angle = bearing * Math.PI / 180;
  return station(`R${i}`, 45 + .36 * Math.cos(angle), -93.5 + .51 * Math.sin(angle), 28);
});
const outlier = station("KOUT", 45, -93.5, 83);
const invalid = [
  {...station("KSPE", 45, -93.5, 90), reportType: "SPECI"},
  {...station("SYNTH", 45, -93.5, 90), isMetro: true},
  station("KCFE", 45, -93.5, 90),
  station("KOOR", 45, -93.5, 900),
];
const raw = build([...ring, outlier, ...invalid], bounds, "temperature", false);
const checked = build([...ring, outlier, ...invalid], bounds, "temperature", true);
assert.equal(raw.stations, 7, "Synthetic, special, and implausible reports are excluded with QC off");
assert.equal(checked.stations, 6);
assert.equal(checked.flagged, 1);
assert.deepEqual(checked.legend.map(({start}) => start), [25]);
assert.ok(raw.legend.length > 2 && raw.legend.every(({start}, i, all) => i === 0 || start === all[i - 1].start + 5));
assert.ok(checked.pixels[(checked.width * Math.floor(checked.height / 2) + Math.floor(checked.width / 2)) * 4 + 3] > 0);
assert.equal(checked.pixels[3], 0, "Outside the airport triangle has a transparent fill");

const afterFront = ring.map((report, i) => ({...report, tempF: i < 3 ? 27 : 50}));
assert.equal(build([...afterFront, outlier], bounds, "temperature", true).flagged, 0,
  "Neighbor QC retains reports near real gradients");

const dewpoint = build([...ring, {...outlier, dewpointF: 90}], bounds, "dewpoint", false);
assert.equal(dewpoint.stations, 6, "Dew point materially above temperature is rejected");
assert.deepEqual(dewpoint.legend.map(({start}) => start), [15]);

const variable = station("KVAR", 45, -93.5, 28, {speedMph: 32, variable: true, direction: 90});
const wind = build([...ring, variable], bounds, "wind", false);
assert.ok(wind.legend.some(({start}) => start >= 15), "Variable-direction reports contribute to wind speed");
assert.ok(wind.windGrid.directions.filter(Number.isFinite).length && wind.windGrid.directions.filter(Number.isFinite).every(direction => Math.abs(direction - 90) < 1e-8),
  "West winds draw eastward arrows and variable direction cannot reverse them");
const unknown = ring.map(report => ({...report, wind: {speedMph: 12, variable: true}}));
assert.equal(build(unknown, bounds, "wind", true).windGrid.directions.filter(Number.isFinite).length, 0, "Variable directions have no arrows");
const conflicting = ring.map((report, i) => ({...report, wind: {speedMph: 12, direction: i % 2 === 0 ? 90 : 270}}));
assert.ok(build(conflicting, bounds, "wind", true).windGrid.directions.filter(Number.isFinite).length < wind.windGrid.directions.filter(Number.isFinite).length, "Conflicting bearings suppress arrows");
console.log("CONT interpolation passed: five-unit fills, geography mask, optional neighbor QC, and coherent downwind vectors.");

const calm = build(ring.map(report => ({...report, wind: {speedMph: 0, direction: 0}})), bounds, "wind", true);
assert.ok(calm.windGrid.values.some(value => value === 0), "Retain calm grid points");
assert.ok(calm.windGrid.directions.every(Number.isNaN));
const slp = build(ring.map((report, i) => ({...report, slpHpa: 1001 + i * 5})).concat(outlier), bounds, "pressure", false);
assert.equal(slp.observations.length, 6);
assert.ok(slp.legend.length >= 3 && slp.legend.every(({start}) => start % 5 === 0));
let darkPixels = 0;
const colors = new Set(slp.legend.map(x => x.color));
for (let i = 0; i < slp.pixels.length; i += 4) {
  if (slp.pixels[i + 3] && !colors.has(`rgb(${slp.pixels[i]},${slp.pixels[i+1]},${slp.pixels[i+2]})`)) darkPixels++;
}
assert.ok(darkPixels > 100, "Distinct darker boundaries divide pressure bands");
