"use strict";
window.WeatherCurrent = (() => {
  const element = id => document.getElementById(id);
  const endpoint = "/api/current";
  const time = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Chicago", month: "numeric", day: "numeric",
    hour: "numeric", timeZoneName: "short",
  });
  const compass = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  const temperature = value => Number.isFinite(value) ? `${value.toFixed(1)}°F` : "—";
  let rendered, busy = false;

  function windLabel(wind) {
    const speed = wind?.speedMph;
    if (!Number.isFinite(speed)) return "—";
    if (speed === 0) return "Calm";
    const direction = wind.variable ? "VRB" : Number.isFinite(wind.direction)
      ? compass[Math.round(wind.direction / 45) % compass.length] : "";
    return `${direction ? `${direction} ` : ""}${speed.toFixed(1)} mph`;
  }

  function render(data) {
    if (data === rendered) return;
    const latest = data.history.find(hour => hour.available);
    const status = latest ? [`Hourly average · ${time.format(new Date(latest.hour))}`] : ["Waiting for all three airport reports"];
    if (latest && latest !== data.history[0]) status.push("Newest hour incomplete");
    if (data.stale) status.push("Background updates delayed");
    else if (data._savedCopy) status.push("Showing saved reports");
    element("current-status").textContent = status.join(" · ");
    element("current-temp").textContent = temperature(latest?.tempF);
    element("current-dewpoint").textContent = temperature(latest?.dewpointF);
    element("current-wind").textContent = windLabel(latest?.wind);
    const rows = data.history.map(hour => {
      const row = document.createElement("tr");
      const stamp = document.createElement("time");
      stamp.dateTime = hour.hour;
      stamp.textContent = time.format(new Date(hour.hour));
      row.insertCell().append(stamp);
      if (!hour.available) {
        const missing = row.insertCell();
        missing.colSpan = 3;
        missing.textContent = "Reports incomplete";
      } else {
        row.insertCell().textContent = temperature(hour.tempF);
        row.insertCell().textContent = temperature(hour.dewpointF);
        row.insertCell().textContent = windLabel(hour.wind);
      }
      return row;
    });
    element("current-history").replaceChildren(...rows);
    rendered = data;
  }

  async function refresh(force = false) {
    if (busy) return;
    const button = element("refresh-current");
    busy = button.disabled = true;
    try {
      const data = await window.WeatherPrepared.read(endpoint, {force});
      // A subscription may already have applied a newer network result.
      if (!data._savedCopy || !rendered || rendered._savedCopy) render(data);
    } catch (error) {
      element("current-status").textContent = rendered
        ? "Refresh unavailable · showing previous hourly reports" : error.message;
    } finally {
      busy = button.disabled = false;
    }
  }

  element("refresh-current").addEventListener("click", () => refresh(true));
  window.WeatherPrepared.subscribe(endpoint, render);
  setInterval(() => {
    if (!document.hidden && !element("current").hidden) refresh();
  }, 30_000);
  return {refresh};
})();
