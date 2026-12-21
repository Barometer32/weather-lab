"use strict";
const assert = require("node:assert/strict"), fs = require("node:fs"), vm = require("node:vm");
const now = Date.parse("2026-12-21T04:13:00Z");
const nodes = {}, subscribers = {};
function node(id) {
  return nodes[id] ??= {
    hidden: id === "aqi-note",
    addEventListener(event, fn) { this[event] = fn; },
    setAttribute(name, value) { this[name] = value; },
    replaceChildren() { this.rendered = true; }
  };
}
let clock = now, reads = 0;
const context = {
  document: {getElementById: node},
  window: {
    WeatherSun: {now: () => clock},
    WeatherPrepared: {
      subscribe(url, callback) { subscribers[url] = callback; },
      async read(url) {
        if (url === "/api/current") return {history: [], nextCheckAt: new Date(now).toISOString(), serverTime: new Date(now).toISOString()};
        assert.equal(url, "/api/aqi");
        reads++;
        throw Error("AQI unavailable");
      }
    }
  },
  setInterval() {}, setTimeout() {}, clearTimeout() {}
};
const flush = () => new Promise(resolve => setImmediate(resolve));
(async () => {
  vm.runInNewContext(fs.readFileSync("static/current-hourly.js", "utf8"), context);
  await flush();
  assert.ok(node("current-history").rendered);
  assert.equal(node("current-aqi").textContent, "—");
  const reading = {observedAt:"2026-12-21T04:00:00Z", checkedAt:"2026-12-21T04:10:00Z",
                   aqi:0, category:"Good", pollutant:"PM2.5"};
  subscribers["/api/aqi"](reading);
  assert.equal(node("current-aqi").textContent, "0");
  node("aqi-details").click();
  assert.equal(node("aqi-note").hidden, false);
  assert.match(node("aqi-note").textContent, /Twin Cities.*Good.*PM2.5.*10:00 PM CT/);
  subscribers["/api/aqi"]({...reading, aqi:19, checkedAt:"2026-12-21T04:12:00Z"});
  subscribers["/api/aqi"]({...reading, _savedCopy:true});
  assert.equal(node("current-aqi").textContent, "19");
  clock += 3 * 3600000;
  await node("refresh-current").click();
  await flush();
  assert.equal(reads, 2);
  assert.equal(node("current-aqi").textContent, "—");
})().catch(error => {console.error(error); process.exitCode = 1;});
