"use strict";
window.WeatherExpmetar = (() => {
  const el = id => document.getElementById(id);
  const panel = el("expmetar"), slider = el("expmetar-timeline"), status = el("expmetar-time");
  const endpoint = "/api/expmetar";
  const stateBounds = [[43.45, -97.22], [49.42, -89.35]];
  const formatTime = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Chicago", month: "short", day: "numeric",
    hour: "numeric", minute: "2-digit", timeZoneName: "short",
  });
  const combined = window.WeatherStationModel;
  const plotOptions = {dot: true, mphBarbs: true, compact: true};
  let map, markers, data, selectedHour, busy = false;

  function reset() {
    map.fitBounds(stateBounds, {padding: [12, 12], animate: false});
  }

  function init() {
    if (map) return;
    map = L.map("expmetar-map", {attributionControl: false, minZoom: 4, maxZoom: 13, zoomSnap: .25});
    for (const [kind, opacity] of [["uscounties", .2], ["usstates", .8]]) {
      L.tileLayer("https://mesonet.agron.iastate.edu/c/tile.py/1.0.0/" + kind + "/{z}/{x}/{y}.png",
        {opacity, attribution: "Boundaries: Iowa Environmental Mesonet"}).addTo(map);
    }
    markers = L.layerGroup().addTo(map);
    reset();
    map.on("zoomend", render);
  }

  function addText(parent, tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
  }

  function popupFor(point) {
    const popup = document.createElement("div");
    popup.className = "expmetar-popup";
    addText(popup, "strong", point.county);
    addText(popup, "p", "Temperature " + point.tempF + "°F · Dewpoint " + point.dewpointF + "°F");
    const wind = point.wind;
    const direction = Number.isFinite(wind.direction) ? " from " + wind.direction + "°" : wind.variable ? " · VRB" : "";
    addText(popup, "p", "Wind " + wind.speedMph + " mph" + direction);
    if (point.isMetro) addText(popup, "p", point.radiusMiles + " miles from each airport");
    for (const report of point.reports) {
      const weight = point.isMetro ? "" : " · " + (report.weight * 100).toFixed(1) + "% · " + report.distanceMiles + " mi";
      addText(popup, "p", report.station + weight + " · " + formatTime.format(new Date(report.time)));
    }
    return popup;
  }

  function draw(plots) {
    markers.clearLayers();
    const occupied = [];
    const ordered = [...plots].sort((a, b) => Number(b.isMetro) - Number(a.isMetro) || a.radiusMiles - b.radiusMiles);
    const dot = L.divIcon({className: "weather-station", iconSize: [16, 16], iconAnchor: [8, 8],
      html: '<span class="expmetar-dot"></span>'});
    for (const point of ordered) {
      const coordinates = [point.lat, point.lon];
      const pixel = map.project(coordinates);
      const f = combined.combinedFootprint(point, plotOptions);
      const box = {left: pixel.x + f.left, right: pixel.x + f.right, top: pixel.y + f.top, bottom: pixel.y + f.bottom};
      const fits = !occupied.some(b => box.left < b.right && box.right > b.left && box.top < b.bottom && box.bottom > b.top);
      let icon = dot;
      if (fits) {
        const plot = combined.combinedStationModel(point, plotOptions);
        icon = L.divIcon({
          className: point.isMetro ? "weather-station expmetar-metro" : "weather-station",
          iconSize: plot.size, iconAnchor: plot.anchor, html: plot.html,
        });
        occupied.push(box);
      }
      L.marker(coordinates, {icon, title: point.county,
        zIndexOffset: fits ? point.isMetro ? 1000 : 500 : 0})
        .bindPopup(() => popupFor(point)).addTo(markers);
    }
  }

  function render() {
    if (panel.hidden || !data) return;
    init();
    const frames = data.history;
    const selected = frames.findIndex(frame => frame.hour === selectedHour);
    const index = selected < 0 ? frames.length - 1 : selected;
    const frame = frames[index];
    draw(frame.plots);
    slider.max = String(frames.length - 1);
    slider.value = String(index);
    slider.disabled = frames.length < 2;
    slider.style.setProperty("--progress", (frames.length > 1 ? 100 * index / (frames.length - 1) : 0) + "%");
    status.textContent = formatTime.format(new Date(frame.hour)) + " · " + frame.plots.length + " counties";
    slider.setAttribute("aria-valuetext", status.textContent);
  }

  function adopt(next) {
    if (next.plotMethod !== "county-weighted-v1" || !next.history?.length
        || next === data || (data && next.checkedAt < data.checkedAt)) return;
    data = next;
    render();
  }

  async function load(force = false) {
    if (busy) return;
    busy = true;
    const button = el("refresh-expmetar");
    button.disabled = true;
    try {
      adopt(await window.WeatherPrepared.read(endpoint, {force}));
    } catch {
      if (!data) status.textContent = "Waiting for hourly airport reports…";
    } finally {
      busy = false;
      button.disabled = false;
    }
  }

  slider.addEventListener("input", () => {
    const index = Number(slider.value);
    selectedHour = index === data.history.length - 1 ? undefined : data.history[index].hour;
    render();
  });
  el("refresh-expmetar").addEventListener("click", () => load(true));
  el("expmetar-reset").addEventListener("click", () => { if (map) reset(); });
  window.WeatherPrepared.subscribe(endpoint, adopt);
  const resize = () => { if (!panel.hidden) map?.invalidateSize({pan: false}); };
  window.WeatherFullscreen.attach({surfaceId: "expmetar-surface", buttonId: "expmetar-fullscreen",
    label: "experimental METAR map", onResize: resize});
  window.addEventListener("weather-layout-resize", resize);
  setInterval(() => { if (!panel.hidden && !document.hidden) load(); }, 30000);
  return {
    select(id) {
      if (id !== "expmetar") return;
      resize();
      render();
      load();
    },
    refresh() { load(); },
  };
})();
