"use strict";

window.WeatherExpPlots = (() => {
  const metro = ["KFCM", "KMIC", "KMSP"];
  const radians = Math.PI / 180;
  const mphPerKnot = 1.150779448;
  const geometryCache = new Map();

  function distanceSquared(a, b) {
    return (a.x - b.x) ** 2 + (a.y - b.y) ** 2;
  }

  function triangle(a, b, c, points) {
    const first = points[a], second = points[b], third = points[c];
    const bx = second.x - first.x, by = second.y - first.y;
    const cx = third.x - first.x, cy = third.y - first.y;
    const divisor = 2 * (bx * cy - by * cx);
    if (Math.abs(divisor) < 1e-12) return null;
    const bSquared = bx * bx + by * by, cSquared = cx * cx + cy * cy;
    const center = {
      x: first.x + (cy * bSquared - by * cSquared) / divisor,
      y: first.y + (bx * cSquared - cx * bSquared) / divisor,
    };
    return {vertices: [a, b, c], center, radiusSquared: distanceSquared(first, center)};
  }

  function neighboringTriples(stations) {
    if (stations.length < 3) return [];
    const longitudeScale = Math.cos(stations.reduce((sum, station) => sum + station.lat, 0) / stations.length * radians);
    const origin = stations[0];
    const points = stations.map(station => ({x: (station.lon - origin.lon) * longitudeScale, y: station.lat - origin.lat}));
    const count = points.length;
    const extent = 16 * Math.max(1, ...points.map(point => Math.hypot(point.x, point.y)));
    points.push({x: -extent, y: -extent}, {x: extent, y: -extent}, {x: 0, y: extent});
    let mesh = [triangle(count, count + 1, count + 2, points)];

    // Bowyer-Watson Delaunay triangulation: replace each open circumcircle
    // with triangles joining its boundary edges to the new station.
    for (let i = 0; i < count; i++) {
      const edges = new Map(), remaining = [];
      for (const face of mesh) {
        if (distanceSquared(points[i], face.center) > face.radiusSquared + 1e-10) {
          remaining.push(face);
          continue;
        }
        const [a, b, c] = face.vertices;
        for (const [from, to] of [[a, b], [b, c], [c, a]]) {
          const key = from < to ? `${from}/${to}` : `${to}/${from}`;
          if (edges.has(key)) edges.delete(key);
          else edges.set(key, [from, to]);
        }
      }
      for (const [a, b] of edges.values()) {
        const face = triangle(a, b, i, points);
        if (face) remaining.push(face);
      }
      mesh = remaining;
    }

    const groups = new Map(), covered = new Set();
    function addGroup(indices) {
      const ids = indices.map(index => stations[index].station).sort();
      groups.set(ids.join("/"), ids);
      for (const index of indices) covered.add(index);
    }
    for (const {vertices} of mesh) {
      if (vertices.every(index => index < count)) addGroup(vertices);
    }
    // A station on a coincident or collinear point still contributes a plot.
    for (let i = 0; i < count; i++) {
      if (covered.has(i)) continue;
      const neighbors = points.slice(0, count).map((point, index) => ({index, distance: distanceSquared(points[i], point)}))
        .filter(entry => entry.index !== i).sort((a, b) => a.distance - b.distance).slice(0, 2);
      addGroup([i, ...neighbors.map(entry => entry.index)]);
    }
    const metroKey = metro.join("/");
    const stationIds = new Set(stations.map(station => station.station));
    if (metro.every(id => stationIds.has(id))) groups.set(metroKey, metro);
    const twinCities = groups.get(metroKey);
    groups.delete(metroKey);
    return [...(twinCities ? [twinCities] : []), ...groups.values()];
  }

  function averageWind(reports) {
    const winds = reports.map(report => {
      const {speedKnots, speedMph, direction, variable} = report.wind ?? {};
      const speed = Number.isFinite(speedKnots) ? speedKnots * mphPerKnot : speedMph;
      return {speed, direction, variable};
    });
    if (winds.some(({speed}) => !Number.isFinite(speed) || speed < 0)) return {};
    if (winds.some(({speed, direction, variable}) => speed > 0 && (variable || !Number.isFinite(direction)))) {
      return {speedMph: winds.reduce((sum, wind) => sum + wind.speed, 0) / 3, variable: true};
    }
    let east = 0, north = 0;
    for (const {speed, direction} of winds) {
      if (!speed) continue;
      east += speed * Math.sin(direction * radians);
      north += speed * Math.cos(direction * radians);
    }
    const speedMph = Math.hypot(east, north) / 3;
    if (speedMph < .05) return {speedMph: 0};
    return {speedMph, direction: (Math.atan2(east, north) / radians + 360) % 360};
  }

  function plots({stations, hour}) {
    const reports = new Map(stations.filter(station => station.reportType === "METAR"
      && Number.isFinite(station.lat) && Number.isFinite(station.lon))
      .map(station => [station.station, station]));
    const locations = [...reports.values()].sort((a, b) => a.station.localeCompare(b.station));
    const key = JSON.stringify(locations.map(({station, lat, lon}) => [station, lat, lon]));
    if (!geometryCache.has(key)) {
      if (geometryCache.size >= 4) geometryCache.delete(geometryCache.keys().next().value);
      geometryCache.set(key, neighboringTriples(locations));
    }
    return geometryCache.get(key).map(ids => {
      const sources = ids.map(id => reports.get(id));
      const mean = field => sources.every(report => Number.isFinite(report[field]))
        ? sources.reduce((sum, report) => sum + report[field], 0) / 3 : null;
      return {
        station: ids.join("/"), contributors: ids, time: hour,
        lat: mean("lat"), lon: mean("lon"), tempF: mean("tempF"),
        dewpointF: mean("dewpointF"), wind: averageWind(sources),
      };
    });
  }

  return {plots};
})();
