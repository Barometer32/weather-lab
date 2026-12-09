"use strict";

globalThis.WeatherContourModel = (() => {
  const radians = Math.PI / 180, milesPerDegree = 69.09;
  const radius = 75, nearestLimit = 45, smoothing = 14;
  const palettes = {
    temperature: [[-80,"501464"],[-35,"623692"],[-10,"505fbb"],[10,"438ac4"],[25,"79c4df"],[40,"c1ddad"],
      [55,"f5e590"],[70,"fab45e"],[85,"e76e44"],[100,"ba3b45"],[130,"711d4a"]],
    dewpoint: [[-100,"573747"],[-30,"855a77"],[-5,"aa8185"],[10,"d2aa91"],[20,"ece1bb"],[30,"b8dcb5"],
      [40,"7fc7a9"],[55,"42a78f"],[70,"237e86"],[85,"2c466f"],[130,"30204c"]],
    wind: [[0,"e8f3ed"],[10,"b0d8d7"],[20,"6eb9cc"],[30,"438bbd"],[45,"5262a6"],
      [60,"6a408e"],[85,"893276"],[155,"491739"]],
  };
  const limits = {
    temperature: {min: -80, max: 135, gap: 8, deviation: 12},
    dewpoint: {min: -100, max: 95, gap: 10, deviation: 14},
    wind: {min: 0, max: 155, gap: 14, deviation: 20},
  };

  function selectReports(stations, field, [[south, west], [north, east]]) {
    const reports = new Map();
    const {min, max} = limits[field];
    for (const station of stations) {
      const {lat, lon, tempF, dewpointF, wind} = station;
      if (station.reportType !== "METAR" || !station.station || station.isMetro || ["KCFE", "METRO", "AVG-METRO"].includes(station.station)
          || !Number.isFinite(lat) || !Number.isFinite(lon) || lat < south || lat > north || lon < west || lon > east) continue;
      if (field === "dewpoint" && (!Number.isFinite(tempF) || !Number.isFinite(dewpointF) || dewpointF > tempF + .9)) continue;
      const value = field === "temperature" ? tempF : field === "dewpoint"
        ? Math.min(tempF, dewpointF) : wind?.speedMph ?? (Number.isFinite(wind?.speedKnots) ? wind.speedKnots * 1.150779 : null);
      if (!Number.isFinite(value) || value < min || value > max) continue;
      const direction = wind?.direction;
      const bearing = field === "wind" && !wind?.variable && Number.isFinite(direction) && direction >= 0 && direction <= 360
        ? direction * radians : null;
      reports.set(station.station, {lat, lon, value, bearing});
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
      const close = nearby(reports.filter(other => other !== report), report.lat, report.lon, 60)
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
    const width = 181, height = 181;
    const values = new Float32Array(width * height).fill(NaN);
    const vectors = [];
    const top = projectLatitude(north), bottom = projectLatitude(south);
    for (let y = 0; y < height; y++) {
      const lat = Math.atan(Math.sinh(top - (top - bottom) * y / (height - 1))) / radians;
      const strip = reports.filter(report => Math.abs(report.lat - lat) < radius / milesPerDegree);
      for (let x = 0; x < width; x++) {
        const lon = west + (east - west) * x / (width - 1);
        const point = sample(nearby(strip, lat, lon, radius), includeWind);
        if (!point) continue;
        values[y * width + x] = point.value;
        if (includeWind && x % 5 === 0 && y % 5 === 0 && point.direction !== null) {
          vectors.push({lat, lon, speed: point.value, direction: point.direction});
        }
      }
    }
    return {values, width, height, vectors};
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
    const width = 900, height = 900, pixels = new Uint8ClampedArray(width * height * 4);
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
        pixels[offset] = color[0];
        pixels[offset + 1] = color[1];
        pixels[offset + 2] = color[2];
        pixels[offset + 3] = Math.round(235 * (2 * support - 1));
      }
    }
    const legend = [...used].sort(([a], [b]) => a - b).map(([start, color]) => ({start, color: `rgb(${color.join(",")})`}));
    return {pixels, width, height, legend};
  }

  function build(stations, bounds, field, qc) {
    const reports = selectReports(stations, field, bounds);
    const accepted = qc ? neighborQC(reports, field) : reports;
    const grid = fieldGrid(accepted, bounds, field === "wind");
    return {...rasterize(grid, field), vectors: grid.vectors,
      stations: accepted.length, flagged: reports.length - accepted.length};
  }

  return {build};
})();
