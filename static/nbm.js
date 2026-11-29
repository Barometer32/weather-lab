"use strict";
window.WeatherNbm = (() => {
  const el = id => document.getElementById(id);
  const refresh = el("nbm-refresh"), status = el("nbm-status");
  const zone = "America/Chicago";
  const hours = new Intl.DateTimeFormat("en-US", {timeZone: zone, weekday: "short", hour: "numeric", timeZoneName: "short"});
  const dateTime = new Intl.DateTimeFormat("en-US", {timeZone: zone, month: "short", day: "numeric",
    hour: "numeric", minute: "2-digit", timeZoneName: "short"});
  const weekday = new Intl.DateTimeFormat("en-US", {timeZone: zone, weekday: "long"});
  const bearings = ["N","NNE","NE","ENE","E","ESE","SE","SSE","S","SSW","SW","WSW","W","WNW","NW","NNW"];
  let busy = false;

  function add(parent, tag, label) {
    const node = document.createElement(tag);
    if (label != null) node.textContent = label;
    parent.append(node);
    return node;
  }

  const unit = (value, suffix) => Number.isFinite(value) ? value + suffix : "—";
  const feet = value => Number.isFinite(value) ? Math.round(value).toLocaleString("en-US") + " ft" : "—";

  function wind(row) {
    if (!Number.isFinite(row.speed)) return "—";
    if (row.speed === 0) return "Calm";
    const heading = Number.isFinite(row.direction) ? bearings[Math.round(row.direction / 22.5) % 16] + " " : "";
    const gust = Number.isFinite(row.gust) && row.gust >= row.speed + 5 ? " G" + row.gust : "";
    return heading + row.speed + gust + " mph";
  }

  function render(data) {
    status.textContent = "Run " + dateTime.format(new Date(data.cycle)) +
      (data.hourly.length < 24 ? " · " + data.hourly.length + " hours available" : "") +
      (data.stale ? " · New guidance delayed" : "");
    const table = el("nbm-hours"), outlook = el("nbm-outlook");
    table.replaceChildren();
    for (const row of data.hourly) {
      const line = add(table, "tr");
      const time = add(line, "th", hours.format(new Date(row.time)));
      time.scope = "row";
      if (row.cycle && row.cycle !== data.cycle) time.title = "From " + dateTime.format(new Date(row.cycle)) + " run";
      for (const label of [unit(row.temp, "°F"), unit(row.dew, "°F"), wind(row), unit(row.sky, "%"), feet(row.base),
        row.noCeiling ? "None" : feet(row.ceiling), unit(row.precip, "%"), unit(row.solar, " W/m²")]) {
        add(line, "td", label);
      }
    }
    outlook.replaceChildren();
    for (const period of data.outlook) {
      const line = add(outlook, "li");
      // Label an overnight period by the evening when it starts.
      const end = Date.parse(period.end);
      const day = weekday.format(new Date(end - 8 * 3600000));
      add(line, "strong", day + (period.isDay ? "" : " night"));
      add(line, "p", period.text);
    }
    el("nbm-results").hidden = false;
  }

  async function load() {
    if (busy) return;
    busy = true;
    refresh.disabled = true;
    try {
      const response = await fetch("/api/nbm", {cache: "no-store"});
      const data = await response.json();
      if (!response.ok) throw Error(data.error || "NBM guidance is unavailable.");
      render(data);
    } catch (error) {
      status.textContent = error.message;
    } finally {
      busy = false;
      refresh.disabled = false;
    }
  }

  refresh.addEventListener("click", load);
  setInterval(() => { if (!document.hidden && !el("nbm").hidden) load(); }, 60000);
  return {load};
})();
