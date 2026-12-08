"use strict";

window.WeatherMetarGrid = (() => {
  const metroAirports = ["KMSP", "KFCM", "KMIC"];
  const metroId = metroAirports.join("/");
  // The existing airport midpoint is the permanent origin of the grid.
  const origin = [(44.8852 + 44.8321 + 45.0623) / 3, (-93.2313 - 93.4705 - 93.3511) / 3];
  const radians = Math.PI / 180, earthMiles = 3958.76;
  const spacing = 40, rowSpacing = spacing * Math.sqrt(3) / 2, maxSourceMiles = 60;
  const maxLatitudeDifference = maxSourceMiles / earthMiles / radians;
  const excluded = new Set(["KSGS", "KSTP", "KANE", "KLVN", "K21D"]);

  function destination(east, north) {
    const arc = Math.hypot(east, north) / earthMiles;
    const bearing = Math.atan2(east, north);
    const lat = origin[0] * radians;
    const nextLat = Math.asin(Math.sin(lat) * Math.cos(arc) + Math.cos(lat) * Math.sin(arc) * Math.cos(bearing));
    const deltaLon = Math.atan2(Math.sin(bearing) * Math.sin(arc) * Math.cos(lat),
      Math.cos(arc) - Math.sin(lat) * Math.sin(nextLat));
    return {lat: nextLat / radians, lon: origin[1] + deltaLon / radians};
  }

  function distanceAndBearing(point, station) {
    const from = point.lat * radians, to = station.lat * radians;
    const lon = (station.lon - point.lon) * radians;
    const halfChord = Math.sin((to - from) / 2) ** 2 + Math.cos(from) * Math.cos(to) * Math.sin(lon / 2) ** 2;
    return {
      id: station.station,
      distance: 2 * earthMiles * Math.asin(Math.sqrt(Math.min(1, halfChord))),
      bearing: Math.atan2(Math.sin(lon) * Math.cos(to), Math.cos(from) * Math.sin(to) - Math.sin(from) * Math.cos(to) * Math.cos(lon)),
    };
  }

  function gridPoints([[south, west], [north, east]]) {
    // The farthest corner bounds the search in the local distance projection.
    const center = {lat: origin[0], lon: origin[1]};
    const radius = Math.max(...[south, north].flatMap(lat => [west, east]
      .map(lon => distanceAndBearing(center, {lat, lon}).distance)));
    const rows = Math.ceil(radius / rowSpacing), columns = Math.ceil(radius / spacing);
    const cells = [];
    for (let row = -rows; row <= rows; row++) {
      for (let column = -columns; column <= columns; column++) {
        const x = (column + (Math.abs(row) % 2) / 2) * spacing, y = row * rowSpacing;
        const anchor = row === 0 && column === 0;
        const point = anchor ? center : destination(x, y);
        if (point.lat >= south && point.lat <= north && point.lon >= west && point.lon <= east) {
          cells.push({...point, station: anchor ? metroId : `grid-${row}-${column}`, radius: Math.hypot(x, y)});
        }
      }
    }
    return cells.sort((a, b) => a.radius - b.radius);
  }

  function widestGap(a, b, c) {
    const low = Math.min(a, b, c), high = Math.max(a, b, c);
    const middle = a + b + c - low - high;
    return Math.max(middle - low, high - middle, 2 * Math.PI - high + low);
  }

  function oppositeQuadrants(a, b, c) {
    const quadrant = angle => Math.floor(angle / (Math.PI / 2));
    const [x, y, z] = [quadrant(a), quadrant(b), quadrant(c)];
    return Math.abs(x - y) === 2 || Math.abs(x - z) === 2 || Math.abs(y - z) === 2;
  }

  function chooseThree(nearby) {
    let opposite;
    // Search in order of the farthest contributor's distance. A gap of at
    // most 180° places the point inside or on the three-airport triangle.
    for (let k = 2; k < nearby.length; k++) {
      let surrounding;
      for (let i = 0; i < k - 1; i++) {
        for (let j = i + 1; j < k; j++) {
          const a = nearby[i], b = nearby[j], c = nearby[k];
          const gap = widestGap(a.bearing, b.bearing, c.bearing);
          if (gap <= Math.PI + 1e-8 && (!surrounding || a.distance + b.distance < surrounding[0].distance + surrounding[1].distance)) {
            surrounding = [a, b, c];
          } else if (!opposite && gap <= 7 * Math.PI / 6 && oppositeQuadrants(a.bearing, b.bearing, c.bearing)) {
            opposite = [a, b, c];
          }
        }
      }
      if (surrounding) return {sources: surrounding, coverage: "surrounding"};
    }
    // Use broad opposing bearings when a full triangle is unavailable.
    return opposite ? {sources: opposite, coverage: "opposing"} : null;
  }

  function speed(report) {
    const {speedKnots, speedMph} = report.wind ?? {};
    return Number.isFinite(speedKnots) ? speedKnots * 1.150779448 : speedMph;
  }

  function validReport(report) {
    return report.reportType === "METAR" && !excluded.has(report.station)
      && [report.lat, report.lon, report.tempF, report.dewpointF, speed(report)].every(Number.isFinite)
      && speed(report) >= 0;
  }

  function blendedPlot(point, contributors, reports, hour, coverage) {
    // Inverse-distance weights, with a one-mile floor for near-coincident points.
    const inverses = contributors.map(source => 1 / Math.max(source.distance, 1));
    const total = inverses.reduce((sum, value) => sum + value, 0);
    const sources = contributors.map((source, i) => ({...source, weight: inverses[i] / total}));
    let tempF = 0, dewpointF = 0, speedMph = 0, east = 0, north = 0;
    for (const {id, weight} of sources) {
      const report = reports.get(id), strength = speed(report) * weight;
      tempF += weight * report.tempF;
      dewpointF += weight * report.dewpointF;
      speedMph += strength;
      if (!report.wind.variable && Number.isFinite(report.wind.direction)) {
        east += strength * Math.sin(report.wind.direction * radians);
        north += strength * Math.cos(report.wind.direction * radians);
      }
    }
    const direction = Math.hypot(east, north) >= .05 ? (Math.atan2(east, north) / radians + 360) % 360 : null;
    return {...point, time: hour, tempF, dewpointF, sources, coverage,
      wind: {speedMph, direction, variable: speedMph > 0 && direction === null}};
  }

  function sites(frames, bounds = [[40, -100], [50, -85]]) {
    const hourlyReports = frames.map(frame => new Map(frame.stations.filter(validReport)
      .map(report => [report.station, report])));
    const locations = [...new Map(hourlyReports.flatMap(reports => [...reports])).values()];
    return gridPoints(bounds).map(point => {
      const nearby = locations.filter(station => Math.abs(station.lat - point.lat) <= maxLatitudeDifference)
        .map(station => distanceAndBearing(point, station))
        .filter(source => source.distance <= maxSourceMiles)
        .sort((a, b) => a.distance - b.distance || a.id.localeCompare(b.id));
      return hourlyReports.map((reports, i) => {
        const selected = point.station === metroId
          ? {sources: metroAirports.map(id => nearby.find(source => source.id === id && reports.has(id))), coverage: "metro"}
          : chooseThree(nearby.filter(source => reports.has(source.id)));
        if (!selected || selected.sources.some(source => !source)) return null;
        return blendedPlot(point, selected.sources, reports, frames[i].hour, selected.coverage);
      });
    }).filter(group => group.some(Boolean));
  }

  return {sites, metroAirports, metroId};
})();
