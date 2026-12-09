"use strict";

importScripts("contour-model.js?v=cont-v1");

self.addEventListener("message", ({data: {key, stations, bounds, field, qc}}) => {
  try {
    const contour = self.WeatherContourModel.build(stations, bounds, field, qc);
    self.postMessage({key, contour}, [contour.pixels.buffer]);
  } catch (error) {
    self.postMessage({key, error: error.message});
  }
});
