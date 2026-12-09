"use strict";

globalThis.WeatherContourModel = (() => {
  const radians = Math.PI / 180, milesPerDegree = 69.09;
  const radius = 115, nearestLimit = 72, smoothing = 14;
  const palettes = {
    temperature: [[-80,"501464"],[-25,"ed399e"],[-15,"e600ee"],[-5,"7600ff"],[5,"0432fa"],[15,"0096ff"],
      [25,"00dbff"],[35,"00ecb4"],[45,"58ee1c"],[55,"c4f000"],[65,"ffe600"],[75,"ff8f00"],
      [85,"fb2409"],[95,"fb1682"],[110,"ffa6e6"],[135,"ffc3d5"]],
    dewpoint: [[-100,"4b294c"],[-25,"96687b"],[0,"bf886a"],[15,"f3d498"],[25,"caeaa0"],[35,"89de86"],
      [45,"20bc8b"],[55,"0a9d99"],[70,"047aac"],[85,"33489c"],[95,"342573"]],
    wind: [[0,"edf7ee"],[5,"b3e1d8"],[15,"6ec8d4"],[25,"449ecb"],[40,"565dba"],
      [60,"6c3c9d"],[85,"a22d85"],[155,"4b153c"]],
    pressure: [[850,"450b40"],[955,"8d1f64"],[980,"ba4286"],[990,"9966aa"],[1000,"4e87c4"],
      [1010,"43bec4"],[1020,"b1df98"],[1030,"eed568"],[1045,"e89047"],[1060,"b64f3e"],[1100,"662238"]],
  };
  const limits = {
    temperature: {min: -80, max: 135, gap: 8, deviation: 12},
    dewpoint: {min: -100, max: 95, gap: 10, deviation: 14},
    wind: {min: 0, max: 155, gap: 14, deviation: 20},
    pressure: {min: 850, max: 1100, gap: 4, deviation: 7},
  };

  function selectReports(stations, field, [[south, west], [north, east]]) {
    const reports = new Map();
    const {min, max} = limits[field];
    for (const station of stations) {
      const {lat, lon, tempF, dewpointF, wind} = station;
      if (station.reportType !== "METAR" || !station.station || station.isMetro || ["KCFE", "METRO", "AVG-METRO"].includes(station.station)
          || !Number.isFinite(lat) || !Number.isFinite(lon) || lat < south || lat > north || lon < west || lon > east) continue;
      if (field === "dewpoint" && (!Number.isFinite(tempF) || !Number.isFinite(dewpointF) || dewpointF > tempF + .9)) continue;
      const value = field === "pressure" ? station.slpHpa : field === "temperature" ? tempF : field === "dewpoint"
        ? Math.min(tempF, dewpointF) : wind?.speedMph ?? (Number.isFinite(wind?.speedKnots) ? wind.speedKnots * 1.150779 : null);
      if (!Number.isFinite(value) || value < min || value > max) continue;
      const direction = wind?.direction;
      const bearing = field === "wind" && !wind?.variable && Number.isFinite(direction) && direction >= 0 && direction <= 360
        ? direction * radians : null;
      reports.set(station.station, {id: station.station, lat, lon, value, bearing});
    }
    return [...reports.values()];
  }

  function nearby(stations, lat, lon, maxMiles) {
    const longitudeMiles = milesPerDegree * Math.cos(lat * radians);
    const result = [];
    for (const station of stations) {
      const north = (station.lat - lat) * milesPerDegree;
      const east = (station.lon - lon) * longitudeMiles;
      const d2 = north * north + east * east;
      if (d2 < maxMiles * maxMiles) result.push({station, d2, angle: Math.atan2(north, east)});
    }
    return result;
  }

  function surrounds(neighbors) {
    const angles = neighbors.map(row => row.angle).sort((a, b) => a - b);
    const gap = Math.PI + 1e-9;
    return 2 * Math.PI + angles[0] - angles.at(-1) <= gap &&
      angles.every((angle, i) => i === 0 || angle - angles[i - 1] <= gap);
  }

  function neighborQC(reports, field) {
    const {gap, deviation} = limits[field];
    return reports.filter(report => {
      const close = nearby(reports.filter(other => other !== report), report.lat, report.lon, field === "pressure" ? 115 : 60)
        .sort((a, b) => a.d2 - b.d2).slice(0, 5);
      if (close.length < 5 || !surrounds(close)) return true;
      const values = close.map(({station}) => station.value).sort((a, b) => a - b);
      const spread = values[4] - values[0];
      // Keep observations in strong gradients. Flag only large departures
      // when surrounding reports agree, and leave the raw report available elsewhere.
      return spread > gap || Math.abs(report.value - values[2]) <= deviation + spread / 2;
    });
  }

  function sample(neighbors, includeWind) {
    if (neighbors.length < 3 || !neighbors.some(row => row.d2 <= nearestLimit ** 2) || !surrounds(neighbors)) return null;
    let value = 0, total = 0, u = 0, v = 0, directed = 0, directionalReports = 0;
    for (const {station, d2} of neighbors) {
      // Softened inverse-square weighting with a taper gives nearby airports
      // more influence without a sharp change as a distant station enters range.
      const weight = (1 - d2 / radius ** 2) ** 2 / (d2 + smoothing ** 2);
      value += station.value * weight;
      total += weight;
      if (includeWind && station.bearing !== null && station.value > 0) {
        const strength = station.value * weight;
        u -= strength * Math.sin(station.bearing);
        v -= strength * Math.cos(station.bearing);
        directed += strength;
        directionalReports++;
      }
    }
    const speed = value / total;
    const direction = speed > 3 && directionalReports >= 2 && Math.hypot(u, v) >= .35 * directed
      ? (Math.atan2(u, v) / radians + 360) % 360 : null;
    return {value: speed, direction};
  }

  function projectLatitude(lat) {
    return Math.asinh(Math.tan(lat * radians));
  }

  function fieldGrid(reports, [[south, west], [north, east]], includeWind) {
    const width = Math.max(42, Math.ceil((east - west) * milesPerDegree * Math.cos((north + south) / 2 * radians) / 7));
    const height = Math.max(42, Math.ceil((north - south) * milesPerDegree / 7));
    const values = new Float32Array(width * height).fill(NaN);
    const directions = includeWind ? new Float32Array(width * height).fill(NaN) : null;
    const top = projectLatitude(north), bottom = projectLatitude(south);
    for (let y = 0; y < height; y++) {
      const lat = Math.atan(Math.sinh(top - (top - bottom) * y / (height - 1))) / radians;
      const longitudeLimit = radius / (milesPerDegree * Math.cos(lat * radians));
      const bins = new Map();
      for (const report of reports) {
        if (Math.abs(report.lat - lat) >= radius / milesPerDegree) continue;
        const bucket = Math.floor(report.lon);
        if (!bins.has(bucket)) bins.set(bucket, []);
        bins.get(bucket).push(report);
      }
      for (let x = 0; x < width; x++) {
        const lon = west + (east - west) * x / (width - 1);
        const strip = [];
        for (let bin = Math.floor(lon - longitudeLimit); bin <= Math.floor(lon + longitudeLimit); bin++) {
          strip.push(...bins.get(bin) || []);
        }
        const point = sample(nearby(strip, lat, lon, radius), includeWind);
        if (!point) continue;
        const index = y * width + x;
        values[index] = point.value;
        if (directions && point.direction !== null) directions[index] = point.direction;
      }
    }
    return {values, width, height, directions};
  }

  function colorAt(field, value) {
    const stops = palettes[field];
    const channel = hex => [0, 2, 4].map(i => Number.parseInt(hex.slice(i, i + 2), 16));
    const upper = stops.findIndex(([stop]) => stop > value);
    if (upper === 0) return channel(stops[0][1]);
    if (upper === -1) return channel(stops.at(-1)[1]);
    const [low, a] = stops[upper - 1], [high, b] = stops[upper];
    const fraction = (value - low) / (high - low), end = channel(b);
    return channel(a).map((part, i) => Math.round(part + (end[i] - part) * fraction));
  }

  function rasterize(grid, field) {
    const width = 1440, height = 960, pixels = new Uint8ClampedArray(width * height * 4);
    const absent = 32767, bands = new Int16Array(width * height).fill(absent);
    const used = new Map();
    const {values, width: columns, height: rows} = grid;
    // Interpolate the scalar surface before assigning a color. This keeps
    // fills as true five-unit bands while avoiding blocky sample-grid edges.
    for (let y = 0, offset = 0; y < height; y++) {
      const fy = (y + .5) * (rows - 1) / height, row = Math.floor(fy), dy = fy - row;
      for (let x = 0; x < width; x++, offset += 4) {
        const fx = (x + .5) * (columns - 1) / width, col = Math.floor(fx), dx = fx - col;
        const i = row * columns + col;
        const upper = values[i] * (1 - dx) + values[i + 1] * dx;
        const lower = values[i + columns] * (1 - dx) + values[i + columns + 1] * dx;
        let value = upper * (1 - dy) + lower * dy, support = 1;
        if (!Number.isFinite(value)) {
          // Soften the coverage edge within a grid cell. More than half the
          // bilinear weight must come from points with surrounding reports.
          value = 0;
          support = 0;
          const corners = [values[i], values[i + 1], values[i + columns], values[i + columns + 1]];
          const weights = [(1 - dx) * (1 - dy), dx * (1 - dy), (1 - dx) * dy, dx * dy];
          for (let corner = 0; corner < corners.length; corner++) {
            if (!Number.isFinite(corners[corner])) continue;
            value += corners[corner] * weights[corner];
            support += weights[corner];
          }
          if (support <= .5) continue;
          value /= support;
        }
        const band = Math.floor(value / 5) * 5;
        if (!used.has(band)) used.set(band, colorAt(field, band + 2.5));
        const color = used.get(band);
        bands[offset / 4] = band;
        pixels[offset] = color[0];
        pixels[offset + 1] = color[1];
        pixels[offset + 2] = color[2];
        pixels[offset + 3] = Math.round(235 * (2 * support - 1));
      }
    }
    // Trace each boundary on both sides in a darker shade of its fill.
    for (let y = 2; y < height - 2; y++) {
      for (let x = 2; x < width - 2; x++) {
        const i = y * width + x, band = bands[i];
        if (band === absent) continue;
        const edge = adjacent => adjacent !== absent && adjacent !== band;
        if (!(edge(bands[i - 2]) || edge(bands[i + 2]) || edge(bands[i - 2 * width]) || edge(bands[i + 2 * width]))) continue;
        for (let channel = 0; channel < 3; channel++) pixels[i * 4 + channel] *= .46;
      }
    }
    const legend = [...used].sort(([a], [b]) => a - b).map(([start, color]) => ({start, color: `rgb(${color.join(",")})`}));
    return {pixels, width, height, legend};
  }

  function build(stations, bounds, field, qc) {
    const reports = selectReports(stations, field, bounds);
    const accepted = qc ? neighborQC(reports, field) : reports;
    const grid = fieldGrid(accepted, bounds, field === "wind");
    return {...rasterize(grid, field), windGrid: grid.directions ? grid : null,
      observations: field === "pressure" ? accepted : [],
      stations: accepted.length, flagged: reports.length - accepted.length};
  }

  return {build};
})();
