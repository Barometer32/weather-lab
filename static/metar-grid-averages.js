"use strict";

window.WeatherMetarGrid = (() => {
  const metroLocations = [
    {station: "KMSP", lat: 44.8852, lon: -93.2313},
    {station: "KFCM", lat: 44.8321, lon: -93.4705},
    {station: "KMIC", lat: 45.0623, lon: -93.3511},
  ];
  const metroAirports = metroLocations.map(({station}) => station);
  const metroId = metroAirports.join("/");
  // The equal-weight centroid of the three airports anchors the grid.
  const origin = ["lat", "lon"].map(key => metroLocations.reduce((sum, airport) => sum + airport[key], 0) / metroLocations.length);
  const radians = Math.PI / 180, earthMiles = 3958.76;
  const spacing = 45, rowSpacing = spacing * Math.sqrt(3) / 2, maxSourceMiles = 60;
  const maxLatitudeDifference = maxSourceMiles / earthMiles / radians;
  const excluded = new Set(["KSGS", "KSTP", "KANE", "KLVN", "K21D"]);

  function destination(east, north, center) {
    const arc = Math.hypot(east, north) / earthMiles;
    const bearing = Math.atan2(east, north);
    const lat = center.lat * radians;
    const nextLat = Math.asin(Math.sin(lat) * Math.cos(arc) + Math.cos(lat) * Math.sin(arc) * Math.cos(bearing));
    const deltaLon = Math.atan2(Math.sin(bearing) * Math.sin(arc) * Math.cos(lat),
      Math.cos(arc) - Math.sin(lat) * Math.sin(nextLat));
    return {lat: nextLat / radians, lon: center.lon + deltaLon / radians};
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
    const hasMetro = south <= origin[0] && origin[0] <= north && west <= origin[1] && origin[1] <= east;
    const center = hasMetro ? {lat: origin[0], lon: origin[1]} : {lat: (south + north) / 2, lon: (west + east) / 2};
    const radius = Math.max(...[south, north].flatMap(lat => [west, east]
      .map(lon => distanceAndBearing(center, {lat, lon}).distance)));
    const rows = Math.ceil(radius / rowSpacing), columns = Math.ceil(radius / spacing);
    const cells = [];
    for (let row = -rows; row <= rows; row++) {
      for (let column = -columns; column <= columns; column++) {
        const x = (column + (Math.abs(row) % 2) / 2) * spacing, y = row * rowSpacing;
        const anchor = hasMetro && row === 0 && column === 0;
        const point = anchor ? center : destination(x, y, center);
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

  function chooseThree(nearby) {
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
          }
        }
      }
      if (surrounding) return surrounding;
    }
    return null;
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

  function weightedSLP(sources, reports) {
    const pressures = sources.map(({id}) => reports.get(id)?.slpHpa);
    return pressures.every(Number.isFinite) ? sources.reduce((sum, source, i) => sum + source.weight * pressures[i], 0) : null;
  }

  function blendedPlot(point, contributors, reports, hour) {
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
    return {...point, time: hour, tempF, dewpointF, sources, coverage: "surrounding", slpHpa: weightedSLP(sources, reports),
      wind: {speedMph, direction, variable: speedMph > 0 && direction === null}};
  }

  function sites(frames, bounds = [[40, -100], [50, -85]], currentHistory = []) {
    const hourlyReports = frames.map(frame => new Map(frame.stations.filter(validReport)
      .map(report => [report.station, report])));
    const locations = new Map();
    for (const report of new Map(hourlyReports.flatMap(reports => [...reports])).values()) {
      const row = Math.floor(report.lat);
      if (!locations.has(row)) locations.set(row, []);
      locations.get(row).push(report);
    }
    const currentByHour = new Map(currentHistory.filter(row => row.available).map(row => [row.hour, row]));
    return gridPoints(bounds).map(point => {
      if (point.station === metroId) {
        const sources = metroLocations.map(airport => ({...distanceAndBearing(point, airport), weight: 1 / 3}));
        return frames.map(({hour}, i) => {
          const average = currentByHour.get(hour);
          return average ? {...point, time: hour, tempF: average.tempF, dewpointF: average.dewpointF,
            wind: average.wind, sources, coverage: "metro", slpHpa: weightedSLP(sources, hourlyReports[i])} : null;
        });
      }
      const nearLatitude = [];
      for (let row = Math.floor(point.lat - maxLatitudeDifference); row <= Math.floor(point.lat + maxLatitudeDifference); row++) {
        nearLatitude.push(...locations.get(row) || []);
      }
      const maxLongitudeDifference = maxLatitudeDifference / Math.cos((Math.abs(point.lat) + maxLatitudeDifference) * radians);
      const nearby = nearLatitude.filter(station => Math.abs(station.lon - point.lon) <= maxLongitudeDifference)
        .map(station => distanceAndBearing(point, station))
        .filter(source => source.distance <= maxSourceMiles)
        .sort((a, b) => a.distance - b.distance || a.id.localeCompare(b.id));
      return hourlyReports.map((reports, i) => {
        const selected = chooseThree(nearby.filter(source => reports.has(source.id)));
        return selected ? blendedPlot(point, selected, reports, frames[i].hour) : null;
      });
    }).filter(group => group.some(Boolean));
  }

  return {sites, metroAirports, metroId};
})();
