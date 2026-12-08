'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const label={},plots={},current={},events={};let interval,tick;
let localMs=Date.parse('2026-10-21T04:03:54Z');
class ClockDate extends Date {constructor(...args){super(...(args.length?args:[localMs]));}static now(){return localMs;}}
const context={window:{},document:{getElementById:id=>({"sun-angle":label,"metar-plots-sun-angle":plots,"current-sun-angle":current})[id],addEventListener:(e,f)=>events[e]=f,hidden:false},Date:ClockDate,Math,setInterval:(f,ms)=>{interval=ms;tick=f;}};
vm.runInNewContext(fs.readFileSync('static/sun-angle.js','utf8'),context);
const sun=context.window.WeatherSun.elevation;
assert.ok(sun(new Date('2026-06-21T18:15:00Z'))>68&&sun(new Date('2026-06-21T18:15:00Z'))<69);
assert.ok(sun(new Date('2026-12-21T18:15:00Z'))>21&&sun(new Date('2026-12-21T18:15:00Z'))<23);
assert.ok(sun(new Date('2026-10-19T06:00:00Z'))<0);
assert.ok(sun(new Date('2026-03-20T12:00:00Z'),0,0)>87);
assert.equal(sun(new Date('2026-10-19T14:00:00-05:00')),sun(new Date('2026-10-19T19:00:00Z')));
assert.ok(Number.isFinite(sun(new Date('2028-02-29T18:00:00Z'))));
assert.match(label.textContent,/^-?\d+\.\d°$/);
assert.equal(plots.textContent,label.textContent);
assert.equal(current.textContent,label.textContent);
assert.equal(interval,10000);events.visibilitychange();
// Fixtures evaluated independently with NOAA's full published main.js calculator.
for(const [stamp,expected] of [
 ['2026-10-21T04:01:54Z',-47.6026392849484],
 ['2026-10-20T18:00:00Z',34.56426780479904],
 ['2026-06-21T18:00:00Z',68.28099749140354],
 ['2026-12-21T13:30:00Z',-3.5752816736953266]
])assert.ok(Math.abs(sun(new Date(stamp))-expected)<1e-8,stamp);
assert.equal(context.window.WeatherSun.latitude,44.925);
assert.equal(context.window.WeatherSun.longitude,-93.463);
// Correct a deliberately wrong device clock using the server timestamp.
context.window.WeatherSun.sync('2026-10-21T04:01:54Z');
assert.equal(label.textContent,'-47.6°');
localMs+=60000;tick();
const expectedAfterMinute=`${sun(new Date('2026-10-21T04:02:54Z')).toFixed(1)}°`;
assert.equal(label.textContent,expectedAfterMinute,'The shared clock advances in real time after synchronization');
assert.equal(current.textContent,label.textContent);
// A late response from an older request must not replace the newer clock.
context.window.WeatherSun.sync('2026-10-21T03:00:00Z',localMs-120000);
assert.equal(label.textContent,expectedAfterMinute);
events.visibilitychange();assert.equal(label.textContent,expectedAfterMinute);
console.log('Sun checks passed: NOAA reference values, Hopkins coordinates, seasons, refraction, time zones, server clock and 10-second refresh.');
