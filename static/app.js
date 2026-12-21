"use strict";
try { for (const key of ["weather-test-location","weather-radar-location-enabled"]) localStorage.removeItem(key); } catch (_) {}
const $ = id => document.getElementById(id);
const central = new Intl.DateTimeFormat("en-US", {timeZone:"America/Chicago", hour:"numeric", minute:"2-digit", timeZoneName:"short"});
const fullTime = new Intl.DateTimeFormat("en-US", {timeZone:"America/Chicago", month:"short", day:"numeric", hour:"numeric", minute:"2-digit", timeZoneName:"short"});
const fmt = v => v == null ? "—" : Math.round(v).toString();
const temp = v => v == null ? "—" : `${fmt(v)}°F`;
const directions = ["N","NE","E","SE","S","SW","W","NW"];
function wind(w) {
  if (w.speedMph == null) return "—";
  if (w.speedMph < 0.5) return "Calm";
  const dir = w.direction == null ? "Variable" : directions[Math.round(w.direction / 45) % 8];
  return `${dir} ${fmt(w.speedMph)} mph`;
}


function cell(row, text) { const td = document.createElement("td"); td.textContent = text; row.append(td); }
let map, nativeLayer, frames = [], overlays = [], index = 0, radarBusy = false, radarRequest = 0;
const radarSite = "KMPX";
let radarPalette = [],radarSaved=false,radarQueued=false,satelliteSaved=false,satelliteQueued=false;
const radarViews = {KMPX:{center:[44.925,-93.462],zoom:8}};
const radarLayers = new Map();
function showFrame(n) {
  if (!overlays.length) return;
  index = (n + overlays.length) % overlays.length;
  nativeLayer.setFrame(overlays[index],radarPalette);
  $("radar-eyebrow").textContent = `${radarSite} · LOWEST TILT · ${frames[index].elevationDegrees}° BASE REFLECTIVITY`;
  $("timeline").value = String(index);
  $("timeline").style.setProperty("--progress", `${frames.length > 1 ? index / (frames.length - 1) * 100 : 0}%`);
  $("timeline").setAttribute("aria-valuetext", `${central.format(new Date(frames[index].time))}, scan ${index + 1} of ${frames.length}`);
  $("radar-time").textContent = `${radarSaved?"Saved · ":""}${fullTime.format(new Date(frames[index].time))} · ${index + 1}/${frames.length}`;
}
function initMap() {
  if (map) return;
  const initial=window.WeatherDefaultViews?.radar()||radarViews[radarSite];
  map = L.map("map", {attributionControl:false,minZoom:5,maxZoom:13,zoomSnap:.5,zoomDelta:.5,wheelPxPerZoomLevel:60}).setView(initial.center,initial.zoom);
  map.createPane("radar"); map.getPane("radar").style.zIndex = 350;
  nativeLayer=NativeRadar.layer().addTo(map);
  window.WeatherRadarRoads.addTo(map,()=>{
    $("map-note").hidden=false;
    $("map-note").textContent="Some road lines could not load. Radar echoes remain available.";
  });
  map.createPane("boundaries"); map.getPane("boundaries").style.zIndex = 410;
  map.getPane("boundaries").style.pointerEvents = "none";
  for (const [layer, opacity] of [["uscounties", 0.35], ["usstates", 0.8]]) {
    const boundaries = L.tileLayer(`https://mesonet.agron.iastate.edu/c/tile.py/1.0.0/${layer}/{z}/{x}/{y}.png`, {
      pane:"boundaries", opacity,
      attribution:'Boundaries: <a href="https://mesonet.agron.iastate.edu/ogc/">Iowa Environmental Mesonet</a>'
    }).addTo(map);
    boundaries.on("tileerror", () => {
      $("map-note").hidden = false;
      $("map-note").textContent = "Some map boundaries could not load. Radar echoes remain available.";
    });
  }

}
function renderRadarLegend(palette) {
  const minimum = 10, maximum = 80;
  $("legend").replaceChildren(); $("legend").className = "legend continuous-legend";
  const bar = document.createElement("div"); bar.className = "reflectivity-gradient";
  bar.style.background = `linear-gradient(to right, ${palette.map(p => `${p.color} ${(p.dbz-minimum)/(maximum-minimum)*100}%`).join(", ")})`;
  const ticks = document.createElement("div"); ticks.className = "reflectivity-ticks";
  for (let dbz=10; dbz<=80; dbz+=10) {
    const tick = document.createElement("span"); tick.textContent = dbz === 80 ? "80+" : String(dbz); ticks.append(tick);
  }
  const label = document.createElement("p"); label.className = "small-note"; label.textContent = "Reflectivity · dBZ";
  $("legend").append(bar,ticks,label);
}
async function loadRadar(force = false) {
  if (radarBusy) return;
  const request = ++radarRequest;
  const selectedTime = frames[index]?.time, followLatest = !frames.length || index === frames.length-1;
  const showInitial = !overlays.length;
  radarBusy = true; $("refresh-radar").disabled = true;
  try {
    initMap();
    $("radar-status").textContent = `Checking latest ${radarSite} scans…`;
    const endpoint = `/api/radar?site=${radarSite}`;
    const data = await window.WeatherPrepared.read(endpoint,{force});
    if (request !== radarRequest) return;
    renderRadarLegend(data.palette); radarPalette=data.palette;radarSaved=!!data._savedCopy;
    const loaded = []; let completed = 0, failures = 0;
    // Show the newest image first. Fetch only frames not already decoded.
    const queue = [...data.frames].reverse();
    async function worker(limit = Infinity) {
      while(completed < limit && queue.length && request === radarRequest && !document.hidden && !$("radar").hidden) {
        const frame = queue.shift(), key = `${data.site}/${data.renderVersion}/${frame.id}`;
        try {
          let entry = radarLayers.get(key);
          if (!entry) {
            const decoded=await window.WeatherPrepared.radar(frame,data);
            if (request !== radarRequest) return;
            entry = {frame,data:decoded}; radarLayers.set(key,entry);
          }
          loaded.push(entry);
          if (showInitial && (!frames.length || frame.time > frames[index].time)) { frames = [entry.frame]; overlays = [entry.data]; showFrame(0); }
        } catch (_) { failures++; }
        completed++;
        if (request === radarRequest) $("radar-status").textContent = `Latest image ready · loading loop ${completed}/${data.frames.length} scans…`;
      }
    }
    if (showInitial) await worker(1);
    await Promise.all([worker(),worker(),worker()]);
    if (request !== radarRequest) return;
    if (!loaded.length) throw new Error("Radar scans could not be loaded. Please try Refresh scans.");
    loaded.sort((a,b)=>a.frame.id.localeCompare(b.frame.id));
    const keep = new Set(loaded.map(entry => `${data.site}/${data.renderVersion}/${entry.frame.id}`));
    for (const [key, entry] of radarLayers) if (!keep.has(key)) { radarLayers.delete(key); }
    frames = loaded.map(x=>x.frame); overlays = loaded.map(x=>x.data);
    $("timeline").max = String(frames.length-1);
    $("timeline").disabled = frames.length < 2;
    const restored = !followLatest && selectedTime ? frames.findIndex(frame => new Date(frame.time) >= new Date(selectedTime)) : -1;
    showFrame(restored >= 0 ? restored : frames.length-1);
    const latest = new Date(frames.at(-1).time), age = (Date.now()-latest.getTime())/60000;
    const startsLate = (new Date(frames[0].time) - new Date(data.windowStart)) / 60000 > 15;
    const gap = frames.some((frame, i) => i && (new Date(frame.time) - new Date(frames[i-1].time)) / 60000 > 15);
    const unavailable = failures + (data.collectionErrors || 0);
    $("radar-status").textContent = `${data.site} · Past 2 hours · ${frames.length} scans · ${central.format(new Date(frames[0].time))} to ${central.format(latest)}${unavailable ? ` · ${unavailable} collection/loading errors` : ""}${startsLate || gap ? " · Some of the two-hour history is unavailable" : ""}${age > 15 ? ` · Latest scan is ${Math.round(age)} minutes old` : ""}${data.historyPending ? " · Earlier scans are filling in" : ""}${data.stale ? " · Background updates delayed" : ""}`;
  } catch(error) {
    if (request !== radarRequest) return;
    $("radar-status").textContent=error.message; $("radar-time").textContent=overlays.length?"Previous radar loop · refresh failed":"Radar unavailable";
  } finally {
    if (request === radarRequest) {
      radarBusy=false; $("refresh-radar").disabled=false;
      $("timeline").disabled=overlays.length<2;
      if(radarQueued){radarQueued=false;setTimeout(()=>{if(!$("radar").hidden)loadRadar();},0);}
    }
  }
}
let forecastBusy = false, forecastData, forecastError, forecastExpiry;
function renderForecast() {
  clearTimeout(forecastExpiry);
  if (!forecastData) return;
  const data = forecastData;
  const now = window.WeatherSun?.now?.() ?? Date.now();
  const periods = data.periods.filter(p => Date.parse(p.endTime) > now);
  if (periods.length && !document.hidden && !$("forecast").hidden) {
    forecastExpiry = setTimeout(() => {
      if (!document.hidden && !$("forecast").hidden) renderForecast();
    }, Date.parse(periods[0].endTime) - now);
  }
  const delayed = data.stale || now - Date.parse(data.checkedAt) > 35 * 60_000;
  const issued = data.updatedAt ? "NWS issued " + fullTime.format(new Date(data.updatedAt)) : "National Weather Service";
  $("forecast-updated").textContent = (data._savedCopy ? "Saved · " : "") + issued;
  const warning = forecastError || (delayed ? "Forecast updates are delayed." : "");
  $("forecast-status").hidden = !warning && periods.length > 0;
  $("forecast-status").textContent = periods.length === 0 ? "No current forecast periods remain. Please refresh." :
    warning ? warning + " Showing the last available forecast." : "";
  drawPeriods($("forecast-periods"), periods);
}
function drawPeriods(list, periods) {
  list.replaceChildren();
  periods.forEach(period => {
    const row = document.createElement("article"); row.className = "forecast-row";
    const name = document.createElement("h2"); name.textContent = period.name;
    const heading = document.createElement("div"); heading.className = "forecast-period-heading";
    heading.append(name);
    if (Number.isFinite(period.temperature)) {
      const temperature = document.createElement("p"); temperature.className = "forecast-temperature";
      const falling=period.temperatureTrend==="falling";
      if(falling)temperature.className+=" falling";
      const label = document.createElement("span"); label.textContent = falling?"Falling":period.isDaytime ? "High" : "Low";
      const value = document.createElement("strong"); value.textContent = `${falling?"↓":""}${period.temperature}°${period.temperatureUnit || "F"}`;
      if(falling)temperature.title=`Falling to ${period.temperature}°${period.temperatureUnit||"F"}${period.trendTargetTime?" by "+period.trendTargetTime:""}`;
      temperature.append(label, value);
      heading.append(temperature);
    }
    const detail = document.createElement("p"); detail.className = "forecast-detail";
    detail.textContent = period.detailedForecast;
    row.append(heading, detail); list.append(row);
  });
}
function acceptForecast(data) {
  forecastData = data;
  forecastError = null;
  if (!$("forecast").hidden) renderForecast();
}
async function loadForecast(force = false) {
  // Repaint before awaiting anything. A suspended tab can have a pending fetch
  // and a day/night boundary may have passed while its timers were stopped.
  renderForecast();
  if (forecastBusy) return;
  forecastBusy = true;
  $("refresh-forecast").disabled = true;
  try {
    const data = await window.WeatherPrepared.read("/api/forecast", {force});
    // A subscription can already have delivered the fresh network response.
    if (data !== forecastData && (!data._savedCopy || !forecastData ||
        Date.parse(data.checkedAt) > Date.parse(forecastData.checkedAt))) acceptForecast(data);
  } catch (error) {
    forecastError = error.message;
    if (forecastData) renderForecast();
    else {
      $("forecast-status").hidden = false;
      $("forecast-status").textContent = forecastError;
    }
  } finally {
    forecastBusy = false;
    $("refresh-forecast").disabled = false;
  }
}

let satelliteMap, satelliteFrames = [], satelliteOverlays = [], satelliteBoundaries = [], satelliteIndex = 0;
let satelliteRequest = 0, satelliteBusy = false, satelliteSignature = "";
function loopSignature(data) {
  return JSON.stringify([data.frames.map(frame=>frame.url),data.boundaries,data.stale,data.unavailableImages,!!data._savedCopy]);
}
const satelliteLayers = new Map();
let satelliteBoundaryKey;
const satelliteBounds = [[0,0],[900,1600]];
function fitSatelliteView() {
  if (!satelliteMap) return;
  if (window.innerWidth <= 600) {
    const size = satelliteMap.getSize();
    // Fill the taller phone viewer with the central part of the native image.
    // The complete original remains available by panning or zooming out.
    satelliteMap.setView([450,800], Math.log2(Math.max(size.x/1600,size.y/900)), {animate:false});
  } else satelliteMap.fitBounds(satelliteBounds, {animate:false});
}
function resetSatelliteView() {
  if (!satelliteMap) return;
  const view=window.WeatherDefaultViews?.satellite?.();
  if (view) satelliteMap.setView(view.center,view.zoom,{animate:false});
  else fitSatelliteView();
}
function initSatelliteMap() {
  if (satelliteMap) return;
  satelliteMap = L.map("satellite-map", {attributionControl:false,crs:L.CRS.Simple,minZoom:-3,maxZoom:2,zoomSnap:0,zoomDelta:.1});
  satelliteMap.createPane("satellite-images"); satelliteMap.getPane("satellite-images").style.zIndex = 350;
  satelliteMap.createPane("satellite-boundaries"); satelliteMap.getPane("satellite-boundaries").style.zIndex = 410;
  satelliteMap.getPane("satellite-boundaries").style.pointerEvents = "none";
  resetSatelliteView();
  satelliteMap.on("resize", () => {
    if (!window.WeatherDefaultViews?.satellite?.()) fitSatelliteView();
  });
}
function showSatelliteFrame(n) {
  if (!satelliteOverlays.length) return;
  satelliteIndex = (n + satelliteOverlays.length) % satelliteOverlays.length;
  satelliteOverlays.forEach((overlay,i) => overlay.setOpacity(i === satelliteIndex ? 1 : 0));
  const stamp = fullTime.format(new Date(satelliteFrames[satelliteIndex].time));
  $("satellite-time").textContent = `${satelliteSaved?"Saved · ":""}${stamp} · ${satelliteIndex + 1}/${satelliteFrames.length}`;
  $("satellite-timeline").value = String(satelliteIndex);
  $("satellite-timeline").style.setProperty("--progress", `${satelliteFrames.length > 1 ? satelliteIndex / (satelliteFrames.length - 1) * 100 : 0}%`);
  $("satellite-timeline").setAttribute("aria-valuetext", `${stamp}, image ${satelliteIndex + 1} of ${satelliteFrames.length}`);
}
async function loadSatellite(force = false) {
  if (satelliteBusy && !force) return;
  const request = ++satelliteRequest;
  const selectedTime = satelliteFrames[satelliteIndex]?.time, followLatest = !satelliteFrames.length || satelliteIndex === satelliteFrames.length-1;
  satelliteBusy = true;
  $("refresh-satellite").disabled = true;
  $("satellite-timeline").disabled = true;

  try {
    initSatelliteMap();
    $("satellite-status").textContent = "Loading local satellite imagery…";
    const data = await window.WeatherPrepared.read("/api/satellite/truecolor",{force});satelliteSaved=!!data._savedCopy;
    if (request !== satelliteRequest) return;
    $("satellite-source").href = data.sourceUrl;
    const boundaryKey = JSON.stringify(data.boundaries);
    if (boundaryKey !== satelliteBoundaryKey) {
      for (const overlay of satelliteBoundaries) satelliteMap.removeLayer(overlay);
      satelliteBoundaries = data.boundaries.map(url => {
        const overlay = L.imageOverlay(url,satelliteBounds,{pane:"satellite-boundaries",interactive:false}).addTo(satelliteMap);
        overlay.on("error", () => { $("satellite-status").textContent = "Some boundaries could not load. Satellite imagery remains available."; });
        return overlay;
      });
      satelliteBoundaryKey = boundaryKey;
    }
    const queue = [...data.frames].reverse(), loaded = []; let failures = 0, completed = 0;
    async function worker() {
      while (queue.length && request === satelliteRequest && !document.hidden && !$("satellite").hidden) {
        const frame = queue.shift();
        try {
          let entry = satelliteLayers.get(frame.url);
          if (!entry) {
            const image = await window.WeatherPrepared.image(frame.url);
            if (request !== satelliteRequest) return;
            if (image.naturalWidth !== data.width || image.naturalHeight !== data.height) throw new Error("Satellite image size changed");
            const overlay = L.imageOverlay(image,satelliteBounds,{opacity:0,pane:"satellite-images",interactive:false}).addTo(satelliteMap);
            entry = {frame,overlay}; satelliteLayers.set(frame.url,entry);
          }
          loaded.push(entry);
          // Show a newly available image without waiting for any older gaps.
          if (followLatest && (!satelliteFrames.length || frame.time > satelliteFrames[satelliteIndex].time)) {
            satelliteFrames.push(entry.frame);
            satelliteOverlays.push(entry.overlay);
            $("satellite-timeline").max = String(satelliteFrames.length - 1);
            showSatelliteFrame(satelliteFrames.length - 1);
          }
        } catch (_) { failures++; }
        completed++;
        if (request === satelliteRequest) $("satellite-status").textContent = `Latest image ready · loading loop ${completed}/${data.frames.length} images…`;
      }
    }
    await Promise.all([worker(),worker()]);
    if (request !== satelliteRequest) return;
    if (!loaded.length) throw new Error("Satellite images could not load. Please try Refresh images.");
    loaded.sort((a,b) => a.frame.time.localeCompare(b.frame.time));
    const keep = new Set(loaded.map(entry=>entry.frame.url));
    for (const [key,entry] of satelliteLayers) if (!keep.has(key)) { satelliteMap.removeLayer(entry.overlay); satelliteLayers.delete(key); }
    satelliteFrames = loaded.map(x => x.frame); satelliteOverlays = loaded.map(x => x.overlay);
    $("satellite-timeline").max = String(satelliteFrames.length - 1);
    $("satellite-timeline").disabled = satelliteFrames.length < 2;
    const restored = !followLatest && selectedTime ? satelliteFrames.findIndex(f => new Date(f.time) >= new Date(selectedTime)) : -1;
    showSatelliteFrame(restored >= 0 ? restored : satelliteFrames.length - 1);
    satelliteSignature = failures ? "" : loopSignature(data);
    const first = new Date(satelliteFrames[0].time), last = new Date(satelliteFrames.at(-1).time), age = (Date.now() - last.getTime()) / 60000;
    const unavailable = failures + (data.unavailableImages || 0);
    const gaps = satelliteFrames.some((f,i) => i && new Date(f.time) - new Date(satelliteFrames[i-1].time) > 15 * 60000);
    $("satellite-status").textContent = `${data.label} · Latest ${satelliteFrames.length}/24 images · ${central.format(first)} to ${central.format(last)}${unavailable ? ` · ${unavailable} images unavailable` : ""}${gaps ? " · Some images are missing" : ""}${age > 20 ? ` · Latest image is ${Math.round(age)} minutes old` : ""}${data.stale ? " · Background updates delayed" : ""}`;
  } catch (error) {
    if (request !== satelliteRequest) return;
    satelliteSignature = "";
    $("satellite-status").textContent = error.message;
    $("satellite-time").textContent = satelliteOverlays.length ? "Previous satellite loop · refresh failed" : "Satellite unavailable";
    $("satellite-timeline").disabled = satelliteOverlays.length < 2;
  } finally {
    if (request === satelliteRequest) { satelliteBusy = false; $("refresh-satellite").disabled = false; if(satelliteQueued){satelliteQueued=false;setTimeout(()=>{if(!$("satellite").hidden)loadSatellite();},0);} }
  }
}

let nbmData, nbmBusy = false, nbmDrawn = "";
function renderNbm(error = "") {
  if ($("nbm").hidden || document.hidden) return;
  const now = window.WeatherSun?.now?.() ?? Date.now();
  const data = nbmData;
  const periods = data?.periods.filter(period=>Date.parse(period.endTime)>now) || [];
  const delayed = data && (data.stale || now-Date.parse(data.initializedAt)>3*3600000);
  const notice = error || (delayed ? "The next model run is delayed. Showing the last complete run." : "");
  $("nbm-status").hidden = !notice;
  $("nbm-status").textContent = notice;
  if (!data) {
    $("nbm-updated").textContent = error ? "Retrying automatically" : "Loading the latest model run…";
    return;
  }
  $("nbm-updated").textContent = (data._savedCopy ? "Saved · " : "") + "Initialized " + fullTime.format(new Date(data.initializedAt));
  const key = JSON.stringify(periods);
  if (key !== nbmDrawn) {
    drawPeriods($("nbm-periods"), periods);
    nbmDrawn = key;
  }
}
function acceptNbm(data) {
  if(nbmData && (Date.parse(data.initializedAt)<Date.parse(nbmData.initializedAt) ||
    (data._savedCopy && !nbmData._savedCopy && data.initializedAt===nbmData.initializedAt))) return;
  nbmData = data;
  renderNbm();
}
async function loadNbm(force=false) {
  if ($("nbm").hidden || document.hidden || nbmBusy) return;
  renderNbm();
  nbmBusy = true;
  $("refresh-nbm").disabled = true;
  try {
    acceptNbm(await window.WeatherPrepared.read("/api/nbm",{force}));
  } catch(error) {
    renderNbm(nbmData ? "Refresh delayed. Showing the last available run." : error.message);
  } finally {
    nbmBusy = false;
    $("refresh-nbm").disabled = false;
  }
}
window.WeatherPrepared.subscribe("/api/nbm", acceptNbm);
$("refresh-nbm").addEventListener("click",()=>loadNbm(true));
setInterval(()=>loadNbm(true),30000);

const tabs = ["current","clouds","radar","satellite","forecast","nbm","air-quality"];
function selectTab(id) {
  window.WeatherFullscreen.select?.(id);
  for(const name of tabs) {$(name).hidden=name!==id; $("tab-"+name).setAttribute("aria-selected",String(name===id)); $("tab-"+name).tabIndex=name===id?0:-1;}
  if(id === "current") window.WeatherCurrent?.refresh();
  window.WeatherMetars?.select(id);
  if(id === "radar") { loadRadar(); setTimeout(()=>map && map.invalidateSize(),0); } else { ++radarRequest; radarBusy=false; $("refresh-radar").disabled=false; }
  if(id === "forecast") loadForecast();
  if(id === "nbm") loadNbm();
  window.WeatherAirQuality?.select(id);
  if(id === "satellite") { loadSatellite(); setTimeout(()=>satelliteMap && satelliteMap.invalidateSize(),0); } else { ++satelliteRequest; satelliteBusy = false; $("refresh-satellite").disabled = false; }
}
for(const id of tabs) {
  $("tab-"+id).addEventListener("click",()=>selectTab(id));
  $("tab-"+id).addEventListener("keydown",event=>{
    if(!["ArrowLeft","ArrowRight","Home","End"].includes(event.key)) return;
    event.preventDefault(); const pos=tabs.indexOf(id);
    const next=event.key==="Home"?0:event.key==="End"?tabs.length-1:(pos+(event.key==="ArrowRight"?1:tabs.length-1))%tabs.length;
    selectTab(tabs[next]); $("tab-"+tabs[next]).focus();
  });
}
$("refresh-forecast").addEventListener("click",()=>loadForecast(true));
$("refresh-radar").addEventListener("click",()=>loadRadar(true));
$("radar-save-view").addEventListener("click",()=>{
  if(!map)return;
  const center=map.getCenter(),button=$("radar-save-view");
  const saved=window.WeatherDefaultViews?.saveRadar([center.lat,center.lng],map.getZoom());
  button.textContent=saved?"Saved":"Not saved";
  button.title=saved?"This radar view will open by default on this device.":"Browser storage is unavailable; the default view could not be saved.";
  setTimeout(()=>{button.textContent="Set default";},2500);
});
$("radar-reset-view").addEventListener("click",()=>{
  if(!map)return;
  const view=window.WeatherDefaultViews?.radar()||radarViews[radarSite];
  map.setView(view.center,view.zoom,{animate:false});
});
$("timeline").addEventListener("input",event=>showFrame(Number(event.target.value)));
window.WeatherFullscreen.attach({surfaceId:"radar-surface",buttonId:"fullscreen",label:"radar",onResize:()=>map?.invalidateSize({pan:false})});
window.WeatherFullscreen.attach({surfaceId:"satellite-surface",buttonId:"satellite-fullscreen",label:"satellite",onResize:()=>satelliteMap?.invalidateSize({pan:false})});
selectTab(tabs[0]);
window.addEventListener("pageshow",event=>{if(event.persisted)selectTab(tabs[0]);});
setTimeout(()=>window.WeatherPrepared.prime(),0);
setInterval(()=>{if(!document.hidden&&!$("radar").hidden)loadRadar();},30000);
// Poll only the small manifest. The subscriber loads changed frames.
setInterval(()=>{
  if(document.hidden || $("satellite").hidden || satelliteBusy) return;
  window.WeatherPrepared.read("/api/satellite/truecolor",{force:true}).catch(()=>{
    satelliteSignature = "";
    $("satellite-status").textContent = "Satellite refresh delayed · retrying automatically";
  });
},15000);

// Expiry is local. Read the prepared forecast a minute after each quarter-hour
// collection so opening the page just before collection cannot add another cycle.
function refreshVisibleForecast() {
  if (!document.hidden && !$("forecast").hidden) loadForecast();
}
function scheduleForecastRefresh() {
  const quarter = 15 * 60_000;
  const now = window.WeatherSun?.now?.() ?? Date.now();
  setTimeout(() => {
    refreshVisibleForecast();
    scheduleForecastRefresh();
  }, quarter - (now - 60_000) % quarter);
}
scheduleForecastRefresh();
window.addEventListener("focus", refreshVisibleForecast);
window.addEventListener("online", refreshVisibleForecast);

$("refresh-satellite").addEventListener("click",()=>loadSatellite(true));

$("satellite-timeline").addEventListener("input",event=>showSatelliteFrame(Number(event.target.value)));
$("satellite-save-view").addEventListener("click",()=>{
  if(!satelliteMap)return;
  const center=satelliteMap.getCenter(),button=$("satellite-save-view");
  const saved=window.WeatherDefaultViews?.saveSatellite([center.lat,center.lng],satelliteMap.getZoom());
  button.textContent=saved?"Default saved":"Could not save";
  button.title=saved?"This satellite view will open by default on this device.":"Browser storage is unavailable. The default view could not be saved.";
  setTimeout(()=>{button.textContent="Set default";},2500);
});
$("satellite-reset").addEventListener("click",resetSatelliteView);
document.addEventListener("visibilitychange",()=>{
  if (!document.hidden) {
    if (!$("current").hidden) window.WeatherCurrent?.refresh();
    if (!$("clouds").hidden) window.WeatherMetars?.refresh();
    if (!$("air-quality").hidden) window.WeatherAirQuality?.select("air-quality");
    if (!$("radar").hidden) loadRadar();
    if (!$("satellite").hidden) loadSatellite();
    refreshVisibleForecast();
    loadNbm(true);
    window.WeatherPrepared.prime();
  }
});


window.WeatherPrepared.subscribe("/api/radar?site=KMPX",()=>{
  if(!$("radar").hidden){if(radarBusy)radarQueued=true;else loadRadar();}
});
window.WeatherPrepared.subscribe("/api/satellite/truecolor",data=>{
  if($("satellite").hidden || document.hidden) return;
  if(satelliteBusy) satelliteQueued=true;
  else if(loopSignature(data)!==satelliteSignature) loadSatellite();
});
window.WeatherPrepared.subscribe("/api/forecast", acceptForecast);
window.addEventListener("weather-layout-resize",()=>{
  if(!$("radar").hidden)map?.invalidateSize({pan:false});
  if(!$("satellite").hidden)satelliteMap?.invalidateSize({pan:false});
});
