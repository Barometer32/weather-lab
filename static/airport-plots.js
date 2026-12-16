"use strict";
// One anchored symbol per airport. An unknown measurement is distinct from
// a report with no present weather or no ceiling.
window.WeatherAirportPlots = (() => {
  const sky = window.WeatherStationModel;
  const number = Number.isFinite;
  const rounded = value => number(value) ? String(Math.round(value)) : "?";
  const hints = {
    temperature:"", dewpoint:"", speed:"",
    direction:"Downwind · ○ Calm · VRB Variable",
    weather:"• None reported · Tap for details",
    visibility:"", ceiling:"1 = 1,000 ft AGL · • None · VV Obscured"
  };
  const terms = {
    RA:"rain", SN:"snow", DZ:"drizzle", SG:"snow grains", IC:"ice crystals", PL:"ice pellets",
    GR:"hail", GS:"small hail", UP:"unknown precipitation", BR:"mist", FG:"fog", FU:"smoke",
    VA:"volcanic ash", DU:"dust", SA:"sand", HZ:"haze", PY:"spray", PO:"dust whirls",
    SQ:"squall", FC:"funnel cloud", SS:"sandstorm", DS:"duststorm", TS:"thunderstorm",
    SH:"showers", FZ:"freezing", MI:"shallow", PR:"partial", BC:"patchy", DR:"drifting",
    BL:"blowing", VC:"nearby"
  };
  function describeWx(wx) {
    if (wx == null) return "Unavailable";
    if (!wx) return "None reported";
    return wx.split(/\s+/).map(code => {
      const words = code.replace(/^[-+]/,"").match(/../g);
      if (!words?.length || words.some(w=>!Object.hasOwn(terms,w))) return code;
      const intensity = code[0]==="-" ? "light " : code[0]==="+" ? "heavy " : "";
      return intensity + words.map(w=>terms[w]).join(" ");
    }).join(", ");
  }
  function ceiling(station) {
    const layer = sky.firstCloudLayer(station);
    if (layer) {
      const feet = layer.baseFtAGL;
      return feet < 1000 ? (feet === 0 ? "<0.1" : String(feet/1000)) : rounded(feet/1000);
    }
    if (sky.skyCode(station)==="VV") return "VV";
    return sky.cloudPlotLabel(station)==="?" ? "?" : "";
  }
  function symbol(station, mode) {
    const wind = station.wind || {};
    const mph = wind.speedMph ?? (number(wind.speedKnots) ? wind.speedKnots*1.150779 : null);
    switch (mode) {
      case "temperature": return rounded(station.tempF);
      case "dewpoint": return rounded(station.dewpointF);
      case "speed": return rounded(mph);
      case "direction":
        if (mph===0) return "○";
        if (wind.variable) return "VRB";
        return number(wind.direction) ? (wind.direction+180)%360 : "?";
      case "weather": return station.wxString ?? "?";
      case "visibility": return String(station.visibilityMi ?? "?");
      case "ceiling": return ceiling(station);
      default: return "?";
    }
  }
  function plot(station, mode) {
    const mark = symbol(station,mode);
    const color = {temperature:"#ac2c23",dewpoint:"#146a47",speed:"#1554ab",weather:"#175c94"}[mode] || "#15211e";
    let graphic;
    if (number(mark)) {
      graphic = '<path transform="rotate('+mark+')" d="M0 -10L5 -3H1.4V10H-1.4V-3H-5Z" fill="#162e44" stroke="white" stroke-width="2.5" paint-order="stroke fill"/>';
    } else if (mark==="") {
      graphic = '<circle r="2.2" fill="#182521" stroke="white" stroke-width="1"/>';
    } else if (mark==="○") {
      graphic = '<circle r="4" fill="white" stroke="#162e44" stroke-width="1.5"/>';
    } else {
      const safe = mark.replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;");
      graphic = '<text text-anchor="middle" dominant-baseline="central" fill="'+color+'" style="font-size:'+(mark.length>4?10:13)+'px">'+safe+'</text>';
    }
    const width = typeof mark==="string" ? Math.max(22, mark.length*8+4) : 22;
    const html = '<svg class="metar-plot" width="'+width+'" height="24" viewBox="-'+width/2+' -12 '+width+' 24" aria-hidden="true">'+graphic+'</svg>';
    return {html,size:[width,24],anchor:[width/2,12]};
  }
  return {hints,describeWx,symbol,plot};
})();
