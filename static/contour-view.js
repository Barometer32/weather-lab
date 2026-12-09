"use strict";

window.WeatherContours = (() => {
  const get = id => document.getElementById("cont-" + id);
  const panel = document.getElementById("cont");
  const products = {
    temperature: {label: "Temperature", unit: "°F"},
    dewpoint: {label: "Dew Point", unit: "°F"},
    wind: {label: "Wind", unit: "mph"},
  };
  const endpoint = "/api/station-plots?view=loop";
  const formatTime = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Chicago", month: "short", day: "numeric", hour: "numeric", timeZoneName: "short",
  });
  const openingView = [[43.68, -95.4], [46.85, -92.18]];
  const historySlider = get("timeline"), refreshButton = get("refresh"), status = get("status");
  const cache = new Map();
  let data, lastResponse, map, overlay, vectorLayer, worker, pending, displayed;
  let revision = 0, index = 0, field = "temperature", followLatest = true, loading = false;

  function initMap() {
    if (map) return;
    map = L.map("cont-map", {minZoom: 5, maxZoom: 11, zoomSnap: .25, attributionControl: false});
    map.fitBounds(openingView, {padding: [24, 24], animate: false});
    const fill = map.createPane("contourFill");
    fill.style.zIndex = "180";
    fill.style.pointerEvents = "none";
    for (const [layer, opacity] of [["uscounties", .22], ["usstates", .78]]) {
      L.tileLayer(`https://mesonet.agron.iastate.edu/c/tile.py/1.0.0/${layer}/{z}/{x}/{y}.png`, {opacity}).addTo(map);
    }
    vectorLayer = L.layerGroup().addTo(map);
    map.on("moveend", drawVectors);
  }

  function drawVectors() {
    vectorLayer.clearLayers();
    if (!displayed || field !== "wind") return;
    const {x: width, y: height} = map.getSize(), occupied = new Set();
    for (const vector of displayed.vectors) {
      const location = [vector.lat, vector.lon], point = map.latLngToContainerPoint(location);
      if (point.x < 18 || point.y < 18 || point.x > width - 18 || point.y > height - 18) continue;
      const tile = `${Math.floor(point.x / 56)},${Math.floor(point.y / 56)}`;
      if (occupied.has(tile)) continue;
      occupied.add(tile);
      const half = Math.min(13, 6 + vector.speed / 4);
      const path = `M16 ${16 + half}V${16 - half}m-4 5 4-5 4 5`;
      const icon = L.divIcon({
        className: "cont-vector", iconSize: [32, 32], iconAnchor: [16, 16],
        html: `<svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true"><path d="${path}" transform="rotate(${vector.direction} 16 16)"/></svg>`,
      });
      L.marker(location, {icon, interactive: false, keyboard: false}).addTo(vectorLayer);
    }
  }

  function clearMap() {
    if (overlay) map.removeLayer(overlay);
    overlay = null;
    displayed = null;
    vectorLayer.clearLayers();
    get("legend").replaceChildren();
  }

  function show(contour) {
    if (contour === displayed) return;
    clearMap();
    if (contour.error) {
      status.textContent = "Contours could not be drawn. Try Refresh.";
      return;
    }
    if (!contour.legend.length) {
      status.textContent = "Too few surrounding airport reports to draw this field.";
      return;
    }
    const canvas = document.createElement("canvas");
    canvas.width = contour.width;
    canvas.height = contour.height;
    const context = canvas.getContext("2d");
    context.putImageData(new ImageData(contour.pixels, contour.width, contour.height), 0, 0);
    overlay = L.imageOverlay(canvas.toDataURL(), data.bounds, {pane: "contourFill", interactive: false}).addTo(map);
    const {unit} = products[field];
    get("legend").replaceChildren(...contour.legend.map(({start, color}) => {
      const item = document.createElement("li"), swatch = document.createElement("i");
      swatch.style.backgroundColor = color;
      swatch.setAttribute("aria-hidden", "true");
      item.append(swatch, `${start}–${start + 5} ${unit}`);
      return item;
    }));
    displayed = contour;
    drawVectors();
  }

  function requestContour(key, frame, qc) {
    if (pending) return;
    if (!worker) {
      worker = new Worker("/static/contour-worker.js?v=cont-v1");
      worker.addEventListener("message", ({data: result}) => {
        pending = null;
        if (result.key.startsWith(revision + ":")) {
          if (cache.size >= 12) cache.delete(cache.keys().next().value);
          cache.set(result.key, result.contour ?? {error: result.error});
        }
        render();
      });
      worker.addEventListener("error", () => {
        if (pending) cache.set(pending, {error: true});
        pending = null;
        worker.terminate();
        worker = null;
        render();
      });
    }
    pending = key;
    worker.postMessage({key, stations: frame.stations, bounds: data.bounds, field, qc});
  }

  function render() {
    if (panel.hidden || !data) return;
    initMap();
    const frame = data.history[index], qc = get("qc").checked;
    historySlider.max = String(data.history.length - 1);
    historySlider.value = String(index);
    historySlider.disabled = data.history.length < 2;
    historySlider.style.setProperty("--progress", `${100 * index / Math.max(1, data.history.length - 1)}%`);
    const time = formatTime.format(new Date(frame.hour));
    get("time").textContent = time;
    historySlider.setAttribute("aria-valuetext", time);
    get("map").setAttribute("aria-label", `${products[field].label} contours for ${time}, in ${products[field].unit}`);
    const key = `${revision}:${index}:${field}:${qc}`, contour = cache.get(key);
    if (contour) {
      status.textContent = `${contour.stations ?? 0} airports${qc ? ` · ${contour.flagged ?? 0} flagged by neighbor check` : ""}${field === "wind" ? " · Arrows point downwind" : ""}${data.stale || data._savedCopy ? " · Saved reports" : ""}`;
      show(contour);
      return;
    }
    clearMap();
    status.textContent = "Drawing contours…";
    try {
      requestContour(key, frame, qc);
    } catch (_) {
      pending = null;
      status.textContent = "Contours could not be drawn. Try Refresh.";
    }
  }

  function adopt(next) {
    if (lastResponse === next || !Array.isArray(next?.history) || !next.bounds) return;
    const history = window.WeatherMetars.readyWindow(next.history);
    if (!history || data && history.at(-1).hour < data.history.at(-1).hour) return;
    if (next._savedCopy && data && !data._savedCopy && next.checkedAt <= data.checkedAt) return;
    if (data && next.checkedAt === data.checkedAt && next._savedCopy === data._savedCopy && next.stale === data.stale) return;
    const selectedHour = data?.history[index]?.hour;
    index = followLatest ? history.length - 1 : Math.max(0, history.findIndex(frame => frame.hour === selectedHour));
    data = {...next, history};
    lastResponse = next;
    revision++;
    cache.clear();
    render();
  }

  async function refresh(force = false) {
    if (panel.hidden || loading) return;
    loading = refreshButton.disabled = true;
    try {
      adopt(await window.WeatherPrepared.read(endpoint, {force}));
      if (!data) status.textContent = "Waiting for four hourly batches of airport reports.";
    } catch (_) {
      status.textContent = data ? "Refresh unavailable · Previous contours retained" : "Airport reports are temporarily unavailable.";
    } finally {
      loading = refreshButton.disabled = false;
    }
  }

  function selectProduct(product) {
    field = product;
    for (const key of Object.keys(products)) {
      const button = get(key);
      button.setAttribute("aria-selected", String(key === field));
      button.tabIndex = key === field ? 0 : -1;
    }
    get("product").setAttribute("aria-labelledby", "cont-" + field);
    render();
  }

  const productKeys = Object.keys(products);
  for (const [i, product] of productKeys.entries()) {
    const button = get(product);
    button.addEventListener("click", () => selectProduct(product));
    button.addEventListener("keydown", event => {
      const move = {ArrowLeft: -1, ArrowRight: 1}[event.key];
      if (!move && event.key !== "Home" && event.key !== "End") return;
      event.preventDefault();
      const next = event.key === "Home" ? 0 : event.key === "End" ? productKeys.length - 1
        : (i + move + productKeys.length) % productKeys.length;
      selectProduct(productKeys[next]);
      get(productKeys[next]).focus();
    });
  }

  get("qc").addEventListener("change", render);
  get("reset").addEventListener("click", () => map?.fitBounds(openingView, {padding: [24, 24], animate: false}));
  refreshButton.addEventListener("click", () => refresh(true));
  historySlider.addEventListener("input", () => {
    index = Number(historySlider.value);
    followLatest = index === data.history.length - 1;
    render();
  });
  function resize() {
    if (!panel.hidden && map) map.invalidateSize({pan: false});
  }
  window.WeatherFullscreen.attach({surfaceId: "cont-surface", buttonId: "cont-fullscreen", label: "contours", onResize: resize});
  window.WeatherPrepared.subscribe(endpoint, adopt);
  window.addEventListener("weather-layout-resize", resize);
  setInterval(() => { if (!document.hidden) refresh(); }, 30_000);
  return {select(id) {
    if (id !== "cont") return;
    initMap();
    resize();
    render();
    refresh();
  }, refresh};
})();
