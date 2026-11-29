"use strict";
(() => {
  const el = id => document.getElementById(id);
  const status = el("nws-status"), matches = el("nws-matches"), result = el("nws-result");
  const refresh = el("nws-refresh");
  const compass = ["N","NNE","NE","ENE","E","ESE","SE","SSE","S","SSW","SW","WSW","W","WNW","NW","NNW"];
  let pending, selected;

  function add(parent, tag, text, css) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (css) node.className = css;
    parent.append(node);
    return node;
  }

  async function load(path, params, signal) {
    const response = await fetch(path + "?" + new URLSearchParams(params), {signal});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Weather data is temporarily unavailable.");
    return data;
  }

  function start(message) {
    pending?.abort();
    pending = new AbortController();
    status.textContent = message;
    return pending.signal;
  }

  function time(value, zone, day = true) {
    const stamp = new Date(value);
    if (!value || !Number.isFinite(stamp.getTime())) return "";
    return new Intl.DateTimeFormat("en-US", {timeZone: zone, weekday: day ? "short" : undefined,
      hour: "numeric", minute: day ? "2-digit" : undefined, timeZoneName: day ? "short" : undefined}).format(stamp);
  }

  const degrees = (value, unit = "F") => value == null ? "—" : value + "°" + (unit || "F");
  const chance = value => value == null ? "" : value + "% precip.";

  function current(data) {
    const node = el("nws-current"), info = data.observation;
    node.replaceChildren();
    if (!info) { add(node, "p", "Current station observations are unavailable."); return; }
    const reading = add(node, "div", null, "nws-reading");
    add(reading, "strong", degrees(info.temperature));
    add(reading, "span", info.conditions);
    add(node, "p", (info.name || info.station) + " · " + time(info.time, data.timeZone), "nws-station");
    const metrics = add(node, "dl", null, "nws-metrics");
    const bearing = Number.isFinite(info.windDirection) ? compass[Math.round(info.windDirection / 22.5) % 16] : "";
    const wind = info.windSpeed == null ? null : info.windSpeed === 0 ? "Calm" :
      [bearing, info.windSpeed + " mph", info.gust ? "gusts " + info.gust : ""].filter(Boolean).join(" ");
    const fields = [
      ["Wind", wind], ["Humidity", info.humidity == null ? null : info.humidity + "%"],
      ["Dewpoint", info.dewpoint == null ? null : degrees(info.dewpoint)],
      ["Pressure", info.pressure == null ? null : info.pressure.toFixed(2) + " inHg"],
      ["Visibility", info.visibility == null ? null : info.visibility + " mi"],
      [info.heatIndex == null ? "Wind chill" : "Heat index",
        info.heatIndex == null && info.windChill == null ? null : degrees(info.heatIndex ?? info.windChill)],
    ];
    for (const [label, value] of fields) {
      if (value == null) continue;
      const field = add(metrics, "div");
      add(field, "dt", label);
      add(field, "dd", value);
    }
  }

  function render(data) {
    current(data);
    const alerts = el("nws-alerts"), hours = el("nws-hours"), outlook = el("nws-outlook"), links = el("nws-links");
    for (const node of [alerts, hours, outlook, links]) node.replaceChildren();
    if (data.alerts === null) add(alerts, "p", "NWS alerts could not be checked.");
    else if (!data.alerts.length) add(alerts, "p", "No active NWS alerts.");
    for (const alert of data.alerts || []) {
      const item = add(alerts, "details", null, "nws-alert");
      item.open = true;
      add(item, "summary", alert.event || "NWS alert");
      if (alert.headline) add(item, "p", alert.headline);
      if (alert.description) add(item, "p", alert.description);
      if (alert.instruction) add(item, "p", alert.instruction);
    }
    if (data.hourly?.periods.length) {
      const strip = add(hours, "div", null, "nws-hour-strip");
      strip.tabIndex = 0;
      strip.setAttribute("aria-label", "Scrollable hourly forecast");
      let lastDay;
      for (const hour of data.hourly.periods) {
        const cell = add(strip, "div", null, "nws-hour");
        const start = new Date(hour.startTime);
        const day = hour.startTime && Number.isFinite(start.getTime())
          ? new Intl.DateTimeFormat("en-US", {timeZone: data.timeZone, weekday: "short"}).format(start) : "";
        add(cell, "strong", (day === lastDay ? "" : day + " ") + time(hour.startTime, data.timeZone, false));
        lastDay = day;
        add(cell, "b", degrees(hour.temperature, hour.temperatureUnit));
        add(cell, "div", hour.shortForecast);
        if (hour.precip != null) add(cell, "div", chance(hour.precip));
        if (hour.windSpeed) add(cell, "div", [hour.windDirection, hour.windSpeed].filter(Boolean).join(" "));
      }
    } else add(hours, "p", "The hourly forecast is unavailable.");
    if (data.forecast?.periods.length) {
      for (const period of data.forecast.periods) {
        const item = add(outlook, "details", null, "nws-outlook-item");
        const summary = add(item, "summary");
        add(summary, "strong", period.name);
        add(summary, "span", " · " + degrees(period.temperature, period.temperatureUnit) + " · " + (period.shortForecast || ""));
        if (period.detailedForecast) add(item, "p", period.detailedForecast);
      }
    } else add(outlook, "p", "The seven-day forecast is unavailable.");
    for (const [key, label] of [["forecast","Official NWS forecast"],["radar","Local NWS radar"],["history","Station history"]]) {
      if (!data.links[key]) continue;
      const link = add(links, "a", label);
      link.href = data.links[key];
      link.target = "_blank";
      link.rel = "noopener";
    }
  }

  async function weather(place, keep = false) {
    matches.hidden = true;
    if (!keep) result.hidden = true;
    refresh.disabled = true;
    const signal = start("Loading weather for " + place.label + "…");
    try {
      const data = await load("/api/nws/weather", {lat: place.lat, lon: place.lon}, signal);
      if (signal.aborted) return;
      render(data);
      selected = place;
      el("nws-place").textContent = place.label;
      result.hidden = false;
      status.textContent = "";
    } catch (error) {
      if (!signal.aborted) status.textContent = error.message;
    } finally {
      if (!signal.aborted) refresh.disabled = false;
    }
  }

  el("nws-search").addEventListener("submit", async event => {
    event.preventDefault();
    const q = el("nws-query").value.trim();
    matches.hidden = true;
    result.hidden = true;
    const signal = start("Searching for locations…");
    try {
      const {places} = await load("/api/nws/places", {q}, signal);
      if (signal.aborted) return;
      if (places.length === 1) { weather(places[0]); return; }
      matches.replaceChildren();
      if (!places.length) { status.textContent = "No matches. Try a city and two-letter state or a ZIP code."; return; }
      status.textContent = "Choose a location or search with a state to narrow the results.";
      for (const place of places) {
        const button = add(add(matches, "li"), "button", place.label, "secondary");
        button.type = "button";
        button.addEventListener("click", () => weather(place));
      }
      matches.hidden = false;
    } catch (error) {
      if (!signal.aborted) status.textContent = error.message;
    }
  });
  refresh.addEventListener("click", () => { if (selected) weather(selected, true); });
})();
