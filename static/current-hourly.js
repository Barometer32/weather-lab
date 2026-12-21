"use strict";
window.WeatherCurrent = (() => {
  const element = id => document.getElementById(id);
  const endpoint = "/api/current";
  const time = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Chicago", hour: "numeric", hour12: true,
  });
  const savedTime = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Chicago", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
  const compass = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  const temperature = value => `${Math.round(value)}°F`;
  let rendered, nextCheck, busy = false;

  const aqiPath = "/api/aqi";
  const details = element("aqi-details"), note = element("aqi-note");
  let lastAqi;
  details.addEventListener("click", () => {
    note.hidden = !note.hidden;
    details.setAttribute("aria-expanded", String(!note.hidden));
  });

  function showAqi(data) {
    if (data && (!lastAqi || Date.parse(data.checkedAt) >= Date.parse(lastAqi.checkedAt))) lastAqi = data;
    const stamp = Date.parse(lastAqi?.observedAt);
    const age = (window.WeatherSun?.now() ?? Date.now()) - stamp;
    const available = Number.isInteger(lastAqi?.aqi) && !lastAqi.stale && age >= 0 && age < 3 * 3600000;
    element("current-aqi").textContent = available ? String(lastAqi.aqi) : "—";
    note.textContent = available
      ? `AirNow · Twin Cities, MN · ${lastAqi.category} · ${lastAqi.pollutant} · ${savedTime.format(stamp)} CT`
      : "AirNow · Twin Cities, MN · Current AQI unavailable";
    details.title = note.textContent;
  }

  function refreshAqi(force) {
    // An unavailable AQI must never delay the airport history.
    window.WeatherPrepared.read(aqiPath, {force}).then(showAqi).catch(() => showAqi());
  }
  window.WeatherPrepared.subscribe(aqiPath, showAqi);
  setInterval(() => {
    if (!document.hidden && !element("current").hidden) refreshAqi(true);
  }, 300_000);

  function schedule(delay = 120_000) {
    clearTimeout(nextCheck);
    nextCheck = setTimeout(() => {
      if (!document.hidden && !element("current").hidden) refresh(true);
    }, delay);
  }

  function render(data) {
    const delay = Date.parse(data.nextCheckAt) - Date.parse(data.serverTime);
    if (!Number.isFinite(delay)) {
      schedule();
      return;
    }
    schedule(data._savedCopy ? 120_000 : Math.max(delay, 1_000));
    if (data === rendered) return;
    // Older browser snapshots can still include an incomplete leading hour.
    const firstComplete = data.history.findIndex(hour => hour.available);
    const history = firstComplete < 0 ? [] : data.history.slice(firstComplete);
    element("current-status").textContent = !history.length ? "No complete hourly reports available" : data._savedCopy
      ? `Saved reports · checked ${savedTime.format(new Date(data.serverTime))} CT`
      : data.stale ? "Background updates delayed" : "";
    const rows = history.map(hour => {
      const row = document.createElement("tr");
      const stamp = document.createElement("time");
      stamp.dateTime = hour.hour;
      stamp.textContent = time.format(new Date(hour.hour)).replace(/\s+/g, "");
      row.insertCell().append(stamp);
      if (!hour.available) {
        const missing = row.insertCell();
        missing.colSpan = 3;
        missing.textContent = "Missing";
      } else {
        const {speedMph, direction} = hour.wind;
        const bearing = Number.isFinite(direction) ? `${compass[Math.round(direction / 45) % compass.length]} ` : "";
        row.insertCell().textContent = temperature(hour.tempF);
        row.insertCell().textContent = temperature(hour.dewpointF);
        row.insertCell().textContent = speedMph <= 3 ? "CALM" : `${bearing}${Math.round(speedMph)} mph`;
      }
      return row;
    });
    element("current-history").replaceChildren(...rows);
    rendered = data;
  }

  async function refresh(force = false) {
    if (busy) return;
    refreshAqi(force);
    const button = element("refresh-current");
    busy = button.disabled = true;
    try {
      const data = await window.WeatherPrepared.read(endpoint, {force});
      // A subscription may already have applied a newer network result.
      if (!data._savedCopy || !rendered || rendered._savedCopy) render(data);
    } catch (error) {
      schedule();
      element("current-status").textContent = rendered
        ? "Refresh unavailable · showing previous hourly reports" : error.message;
    } finally {
      busy = button.disabled = false;
    }
  }

  element("refresh-current").addEventListener("click", () => refresh(true));
  window.WeatherPrepared.subscribe(endpoint, render);
  refresh();
  return {refresh};
})();
