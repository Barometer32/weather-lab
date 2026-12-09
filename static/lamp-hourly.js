"use strict";
window.WeatherLamp = (() => {
  const el = id => document.getElementById(id);
  const endpoint = "/api/lamp";
  const central = {timeZone: "America/Chicago"};
  const day = new Intl.DateTimeFormat("en-US", {...central, month: "short", day: "numeric"});
  const hour = new Intl.DateTimeFormat("en-US", {...central, hour: "numeric"});
  const fullTime = new Intl.DateTimeFormat("en-US", {
    ...central, month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short",
  });
  const compass = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  const cloudCodes = {Clear: "CLR", Few: "FEW", Scattered: "SCT", Broken: "BKN", Overcast: "OVC"};
  const fields = [
    {label: "Temp. (°F)", value: row => row.tempF},
    {label: "Dew point (°F)", value: row => row.dewpointF},
    {label: "Wind dir.", value: windDirection},
    {label: "Wind (mph)", value: row => row.windMph},
    {label: "Clouds", value: row => cloudCodes[row.cloudCover], hint: row => row.cloudCover},
    {label: "Ceiling (kft)", value: row => row.ceilingKft, hint: row =>
      row.ceilingKft === ">12" ? "Above 12,000 feet or unlimited" : undefined},
    {label: "Precip. (%)", value: row => row.precipChance, hint: row =>
      `${fullTime.format(new Date(row.time))} to ${fullTime.format(new Date(row.endTime))}`},
  ];
  let data, error, busy = false;

  function windDirection(row) {
    if (row.windMph == null) return null;
    if (row.windMph <= 3) return "CALM";
    return row.windDirection == null ? "VRB" : compass[Math.round(row.windDirection / 45) % 8];
  }

  function header(row, scope, text) {
    const cell = document.createElement("th");
    cell.scope = scope;
    cell.textContent = text;
    row.append(cell);
    return cell;
  }

  function renderTable(rows) {
    const dates = document.createElement("tr");
    const times = document.createElement("tr");
    const clockLabel = header(dates, "col", "Time (CT)");
    clockLabel.className = "lamp-field";
    clockLabel.rowSpan = 2;
    const fieldRows = fields.map(({label}) => {
      const row = document.createElement("tr");
      header(row, "row", label).className = "lamp-field";
      return row;
    });
    let previousDay, dateHeader;
    for (const row of rows) {
      const valid = new Date(row.time);
      const date = day.format(valid);
      const newDay = date !== previousDay;
      if (newDay) dateHeader = header(dates, "colgroup", date);
      else dateHeader.colSpan += 1;
      previousDay = date;

      const column = header(times, "col", "");
      const time = document.createElement("time");
      time.dateTime = row.time;
      time.title = fullTime.format(valid);
      time.textContent = hour.format(valid).replace(/\s+/g, "");
      column.append(time);
      if (newDay) column.dataset.newDay = "";

      fields.forEach(({value, hint}, index) => {
        const cell = fieldRows[index].insertCell();
        cell.textContent = value(row) ?? "—";
        const detail = hint?.(row);
        if (detail) cell.title = detail;
        if (newDay) cell.dataset.newDay = "";
      });
    }
    el("lamp-hours").replaceChildren(dates, times);
    el("lamp-fields").replaceChildren(...fieldRows);
  }

  function render() {
    if (el("lamp").hidden) return;
    const now = Date.now();
    const rows = (data?.rows || []).filter(row => Date.parse(row.time) > now);
    if (data) {
      el("lamp-cycle").textContent = `NWS LAMP run ${fullTime.format(new Date(data.cycle))}`;
    }
    const status = error || (data?.stale ? "The latest LAMP run is delayed." : data?._savedCopy ? "Showing saved guidance" : "");
    el("lamp-status").textContent = status || (data && !rows.length ? "Waiting for the next LAMP run." : "");
    el("lamp-status").hidden = !el("lamp-status").textContent;
    el("lamp-table").hidden = rows.length === 0;
    if (rows.length) renderTable(rows);
  }

  function update(next) {
    if (data && (next.cycle < data.cycle || (next._savedCopy && !data._savedCopy && next.cycle === data.cycle))) return;
    data = next;
    error = null;
    render();
  }

  async function refresh(force = false) {
    if (busy || el("lamp").hidden) return;
    busy = el("refresh-lamp").disabled = true;
    try {
      update(await window.WeatherPrepared.read(endpoint, {force}));
    } catch (problem) {
      error = problem.message;
      render();
    } finally {
      busy = el("refresh-lamp").disabled = false;
    }
  }

  window.WeatherPrepared.subscribe(endpoint, update);
  el("refresh-lamp").addEventListener("click", () => refresh(true));
  setInterval(() => {
    if (!document.hidden && !el("lamp").hidden) {
      render();
      refresh();
    }
  }, 60_000);
  return {select(id) { if (id === "lamp") { render(); refresh(); } }, refresh};
})();
