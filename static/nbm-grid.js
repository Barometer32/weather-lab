"use strict";
window.WeatherNbm = (() => {
  const el = id => document.getElementById(id);
  const refresh = el("nbm-refresh");
  const zone = "America/Chicago";
  const hourTime = new Intl.DateTimeFormat("en-US", {timeZone: zone, weekday: "short", hour: "numeric", timeZoneName: "short"});
  const runTime = new Intl.DateTimeFormat("en-US", {timeZone: zone, month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short"});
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
  const feet = value => Number.isFinite(value) ? value.toLocaleString("en-US") + " ft" : "—";

  function wind(row) {
    if (!Number.isFinite(row.speed)) return "—";
    if (row.speed <= 3) return "Calm";
    const heading = Number.isFinite(row.direction) ? bearings[Math.round(row.direction / 22.5) % 16] + " " : "";
    const gust = Number.isFinite(row.gust) && row.gust >= row.speed + 5 ? " G" + row.gust : "";
    return heading + row.speed + gust + " mph";
  }

  function render(data) {
    el("nbm-status").textContent = "Hourly run " + runTime.format(new Date(data.cycle)) +
      (data.hourly.length < 24 ? " · " + data.hourly.length + " hours available" : "") +
      (data.stale ? " · New guidance delayed" : "");
    const table = el("nbm-hours");
    table.replaceChildren();
    for (const row of data.hourly) {
      const line = add(table, "tr");
      add(line, "th", hourTime.format(new Date(row.time))).scope = "row";
      const layers = row.layers.some(Number.isFinite) ? row.layers.map(value => unit(value, "%")).join(" / ") : "—";
      const amount = row.amount > 0 && row.amount < .01 ? "<0.01 in" : row.amount.toFixed(2) + " in";
      for (const value of [unit(row.temp, "°F"), unit(row.dew, "°F"), wind(row), unit(row.sky, "%")]) {
        add(line, "td", value);
      }
      add(line, "td", layers).title = "Primary, secondary, and tertiary cloud coverage";
      add(line, "td", feet(row.base));
      add(line, "td", feet(row.ceiling));
      for (const value of [unit(row.precip, "%"), amount]) {
        const cell = add(line, "td", value);
        cell.className = "nbm-amount";
        cell.title = runTime.format(new Date(row.time)) + " to " + runTime.format(new Date(row.endTime));
      }
      add(line, "td", unit(row.solar, " W/m²"));
    }
    el("nbm-outlook-status").textContent = data.outlookCycle
      ? "Outlook run " + runTime.format(new Date(data.outlookCycle)) + (data.outlookStale ? " · New guidance delayed" : "")
      : "Preparing the seven-day outlook…";
    const outlook = el("nbm-outlook");
    outlook.replaceChildren();
    for (const period of data.outlook) {
      const line = add(outlook, "li");
      add(line, "strong", weekday.format(new Date(period.start)) + (period.isDay ? "" : " night"));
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
      el("nbm-status").textContent = error.message;
    } finally {
      busy = false;
      refresh.disabled = false;
    }
  }

  refresh.addEventListener("click", load);
  setInterval(() => { if (!document.hidden && !el("nbm").hidden) load(); }, 60000);
  return {load};
})();
