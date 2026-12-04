"use strict";

window.WeatherCurrent = (() => {
  const el = id => document.getElementById(id);
  const endpoint = "/api/current";
  const directions = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  const clock = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Chicago", month: "short", day: "numeric", hour: "numeric", timeZoneName: "short",
  });
  const button = el("refresh-observations");
  const stamp = el("observations-time");
  let data, history = [], active = false, busy = false;

  const timeText = hour => clock.format(new Date(hour));
  const degrees = value => Number.isFinite(value) ? `${Math.round(value)}°F` : "—";
  function windText(wind) {
    if (!Number.isFinite(wind?.speedMph)) return "—";
    if (wind.speedMph < 3) return "Calm";
    const direction = Number.isFinite(wind.direction)
      ? directions[Math.round(wind.direction / 45) % 8] : wind.variable ? "VRB" : "";
    return `${direction ? direction + " " : ""}${Math.round(wind.speedMph)} mph`;
  }

  function render() {
    if (!active || !data) return;
    const latest = history[0];
    el("observations-temperature").textContent = degrees(latest.blend?.tempF);
    el("observations-dewpoint").textContent = degrees(latest.blend?.dewpointF);
    el("observations-wind").textContent = windText(latest.blend?.wind);
    const status = latest.blend ? timeText(latest.hour) : `Waiting for all three reports · ${timeText(latest.hour)}`;
    stamp.textContent = `${data._savedCopy ? "Saved · " : ""}${status}${data.stale ? " · Background updates delayed" : ""}`;
    const rows = history.map(({hour, blend}) => {
      const row = document.createElement("tr");
      const time = document.createElement("th");
      time.scope = "row";
      time.textContent = timeText(hour);
      row.append(time);
      for (const text of [degrees(blend?.tempF), degrees(blend?.dewpointF), windText(blend?.wind)]) {
        const cell = document.createElement("td");
        cell.textContent = text;
        row.append(cell);
      }
      return row;
    });
    el("observations-history").replaceChildren(...rows);
  }

  function adopt(next) {
    if (data === next) return;
    if (next.history?.length !== 12) throw Error("Hourly Twin Cities reports are unavailable.");
    if (data && (next.history.at(-1).hour < data.history.at(-1).hour || next.checkedAt < data.checkedAt
      || next._savedCopy && !data._savedCopy && next.checkedAt === data.checkedAt)) return;
    history = next.history.map(frame => ({hour: frame.hour, blend: window.WeatherMetarGrid.estimateMetro(frame)})).reverse();
    data = next;
    render();
  }

  async function load(force = false) {
    if (busy) return;
    busy = true;
    button.disabled = true;
    try {
      adopt(await window.WeatherPrepared.read(endpoint, {force}));
    } catch (error) {
      stamp.textContent = data ? `${error.message} Previous reports retained.` : error.message;
    } finally {
      button.disabled = false;
      busy = false;
    }
  }

  button.addEventListener("click", () => load(true));
  window.WeatherPrepared.subscribe(endpoint, adopt);
  setInterval(() => { if (active && !document.hidden) load(true); }, 30000);
  return {
    select(id) {
      active = id === "current";
      if (active) { render(); load(); }
    },
    refresh() { if (active) load(true); },
  };
})();
