"use strict";

window.WeatherMetarGrid = (() => {
  const earthMiles = 3958.76;
  const radians = Math.PI / 180;
  const spacing = 45;
  const rowSpacing = Math.sqrt(3) / 2;
  const mphPerKnot = 1.150779;
  const metroAirports = [
    {id: "KMSP", lat: 44.8852, lon: -93.2313},
    {id: "KFCM", lat: 44.8321, lon: -93.4705},
    {id: "KMIC", lat: 45.0623, lon: -93.3511},
  ];
  const bounds = [[40, -100], [50, -85]];
  const xyz = (lat, lon) => [
    Math.cos(lat * radians) * Math.cos(lon * radians),
    Math.cos(lat * radians) * Math.sin(lon * radians),
    Math.sin(lat * radians),
  ];
  const chordSquared = (a, b) => (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2;
  const miles = distance => 2 * earthMiles * Math.asin(Math.min(1, Math.sqrt(distance) / 2));

  // The normal to the plane through the three airports is equidistant from
  // all three on the sphere. Choose its Minnesota-facing end.
  const [a, b, c] = metroAirports.map(({lat, lon}) => xyz(lat, lon));
  const [u, v, w] = b.map((value, i) => value - a[i]);
  const [x, y, z] = c.map((value, i) => value - a[i]);
  let normal = [v * z - w * y, w * x - u * z, u * y - v * x];
  if (normal.reduce((dot, value, i) => dot + value * a[i], 0) < 0) normal = normal.map(value => -value);
  const center = Object.freeze([
    Math.atan2(normal[2], Math.hypot(normal[0], normal[1])) / radians,
    Math.atan2(normal[1], normal[0]) / radians,
  ]);

  function gridPosition(east, north) {
    const [lat, lon] = center.map(value => value * radians);
    const heading = Math.atan2(east, north);
    const arc = Math.hypot(east, north) * spacing / earthMiles;
    const nextLat = Math.asin(Math.sin(lat) * Math.cos(arc) + Math.cos(lat) * Math.sin(arc) * Math.cos(heading));
    const nextLon = lon + Math.atan2(Math.sin(heading) * Math.sin(arc) * Math.cos(lat),
      Math.cos(arc) - Math.sin(lat) * Math.sin(nextLat));
    return [nextLat / radians, nextLon / radians];
  }

  const centerVector = xyz(...center);
  const metroPoint = {station: "AVG-METRO", lat: center[0], lon: center[1], vector: centerVector};
  const [[south, west], [north, east]] = bounds;
  const extent = Math.ceil(Math.max(...[south, north].flatMap(lat =>
    [west, east].map(lon => miles(chordSquared(centerVector, xyz(lat, lon)))))) / (spacing * rowSpacing));
  const grid = [];
  for (let row = -extent; row <= extent; row++) {
    for (let col = -extent; col <= extent; col++) {
      if (row === 0 && col === 0) continue;
      // Shift alternating rows by half a step to form equilateral triangles.
      const [lat, lon] = gridPosition(col + Math.abs(row % 2) / 2, row * rowSpacing);
      if (lat >= south && lat <= north && lon >= west && lon <= east) {
        grid.push({station: `AVG-${col},${row}`, lat, lon, vector: xyz(lat, lon)});
      }
    }
  }
  grid.sort((a, b) => chordSquared(a.vector, centerVector) - chordSquared(b.vector, centerVector));

  function bearing(point, site) {
    const lat = point.lat * radians, targetLat = site.lat * radians;
    const deltaLon = (site.lon - point.lon) * radians;
    const east = Math.sin(deltaLon) * Math.cos(targetLat);
    const north = Math.cos(lat) * Math.sin(targetLat) - Math.sin(lat) * Math.cos(targetLat) * Math.cos(deltaLon);
    return (Math.atan2(east, north) + 2 * Math.PI) % (2 * Math.PI);
  }

  function coverage(sources) {
    const bearings = sources.map(source => source.bearing).filter(angle => angle !== null).sort((a, b) => a - b);
    const quadrants = new Set(bearings.map(angle => Math.floor(angle / (Math.PI / 2))));
    const opposite = [...quadrants].some(quadrant => quadrants.has((quadrant + 2) % 4));
    // A plot is surrounded when the stations cannot all fit in an open semicircle.
    const surrounded = bearings.length >= 2 && bearings.every((angle, i) =>
      (bearings[i + 1] ?? bearings[0] + 2 * Math.PI) - angle <= Math.PI + 1e-9);
    return (surrounded ? 8 : opposite ? 4 : 0) + quadrants.size;
  }

  function chooseSources(point, sites) {
    const ranked = sites.map(site => ({site, distance: chordSquared(point.vector, site.vector)}))
      .sort((a, b) => a.distance - b.distance);
    // Search within one grid step, extending the radius in sparse areas to
    // at most 1.5 times the distance to the third-nearest station.
    const radius = Math.max(spacing, 1.5 * miles(ranked[2].distance));
    const maxDistance = 4 * Math.sin(radius / (2 * earthMiles)) ** 2;
    const nearby = ranked.filter(source => source.distance <= maxDistance).map(source => ({
      ...source,
      miles: miles(source.distance),
      bearing: source.distance > 1e-18 ? bearing(point, source.site) : null,
    }));
    const closest = nearby[0];
    let best = nearby.slice(0, 3);
    let bestCoverage = coverage(best), bestDistance = best.reduce((sum, source) => sum + source.miles, 0);
    for (let i = 1; i < nearby.length - 1; i++) {
      for (let j = i + 1; j < nearby.length; j++) {
        const sources = [closest, nearby[i], nearby[j]];
        const score = coverage(sources);
        const distance = closest.miles + nearby[i].miles + nearby[j].miles;
        if (score > bestCoverage || (score === bestCoverage && distance < bestDistance)) {
          best = sources;
          bestCoverage = score;
          bestDistance = distance;
        }
      }
    }
    return best;
  }

  function stationWind(wind) {
    const knots = wind?.speedKnots;
    const mph = Number.isFinite(knots) && knots >= 0 ? knots * mphPerKnot : wind?.speedMph;
    const speedMph = Number.isFinite(mph) && mph >= 0 ? mph : null;
    const bearing = wind?.direction;
    const variable = wind?.variable === true;
    const direction = speedMph > 0 && !variable && Number.isFinite(bearing) && bearing >= 0 && bearing <= 360
      ? bearing % 360 : null;
    return {speedMph, direction, variable};
  }

  function averageWind(contributors) {
    let east = 0, north = 0, vectorWeight = 0, directed = false;
    let speedSum = 0, speedWeight = 0, variable = false;
    for (const {wind, weight} of contributors) {
      const {speedMph, direction} = wind;
      if (speedMph === null) continue;
      speedSum += speedMph * weight;
      speedWeight += weight;
      if (speedMph === 0 || direction !== null) vectorWeight += weight;
      if (direction !== null) {
        east += weight * speedMph * Math.sin(direction * radians);
        north += weight * speedMph * Math.cos(direction * radians);
        directed = true;
      }
      variable ||= wind.variable;
    }
    const meanSpeedMph = speedWeight > 0 ? speedSum / speedWeight : null;
    // Speeds with no bearing contribute only to the scalar mean. Calm reports
    // count as zero vectors, and a directed result uses one vector for both fields.
    if (!directed) return {speedMph: meanSpeedMph, direction: null, variable};
    const speedMph = Math.hypot(east, north) / vectorWeight;
    const direction = speedMph >= .05 ? (Math.atan2(east, north) / radians + 360) % 360 : null;
    return {speedMph: direction === null ? 0 : speedMph, direction, variable: false};
  }

  function blend(point, sources, frames, metro = false) {
    const distances = sources.map(source => miles(source.distance));
    const weights = distances.map(distance => metro ? 1 : 1 / Math.max(1, distance));
    const total = weights.reduce((sum, weight) => sum + weight, 0);
    const contributors = sources.map(({site}, i) => ({
      station: site.station, miles: distances[i], weight: weights[i] / total,
    }));
    return frames.map(({hour}, index) => {
      const reports = sources.map(({site}) => site.reports[index]);
      function mean(field) {
        const values = reports.map(report => report[field]);
        return values.every(Number.isFinite)
          ? values.reduce((sum, value, i) => sum + contributors[i].weight * value, 0)
          : null;
      }
      return {
        station: point.station, lat: point.lat, lon: point.lon, time: hour,
        name: metro ? "Twin Cities average" : "Three-station grid estimate",
        tempF: mean("tempF"), dewpointF: mean("dewpointF"),
        wind: averageWind(reports.map((report, i) => ({
          wind: stationWind(report.wind), weight: contributors[i].weight,
        }))),
        contributors,
      };
    });
  }

  function estimateLoop(frames) {
    const byHour = frames.map(({stations}) => new Map(stations.filter(report => report.reportType === "METAR"
      && [report.lat, report.lon, report.tempF].every(Number.isFinite))
      .map(report => [report.station, report])));
    // Use the same reporting stations in all four frames so the blend is
    // comparable when stepping through the loop.
    const sites = [];
    for (const [station, latest] of byHour.at(-1)) {
      const reports = byHour.map(hour => hour.get(station));
      if (reports.every(Boolean)) sites.push({
        station, reports, lat: latest.lat, lon: latest.lon, vector: xyz(latest.lat, latest.lon),
      });
    }
    if (sites.length < 3) return [];
    sites.sort((a, b) => a.station.localeCompare(b.station));
    const metro = metroAirports.map(({id}) => sites.find(site => site.station === id));
    const points = metro.every(Boolean) ? [blend(metroPoint,
      metro.map(site => ({site, distance: chordSquared(centerVector, site.vector)})), frames, true)] : [];
    for (const point of grid) points.push(blend(point, chooseSources(point, sites), frames));
    return points;
  }

  return {estimateLoop};
})();
