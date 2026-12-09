"use strict";

importScripts("contour-model.js?v=usa-v1");

self.addEventListener("message", ({data: {key, stations, bounds, field, qc}}) => {
  try {
    const contour = self.WeatherContourModel.build(stations, bounds, field, qc);
    const transfer = [contour.pixels.buffer];
    if (contour.windGrid) transfer.push(contour.windGrid.values.buffer, contour.windGrid.directions.buffer);
    self.postMessage({key, contour}, transfer);
  } catch (error) {
    self.postMessage({key, error: error.message});
  }
});
