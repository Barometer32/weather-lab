# Weather Lab

Personal weather site: https://weather-lab.cloud.run

Current project: `weather-lab-rebuild-261208`, region `us-central1`.
GitHub branch: `experimental-airport-plots`.

## Current pages

- **CURRENT** opens first and loads a compact snapshot of the latest complete KMSP, KFCM, and KMIC average and the 12 hours before it. The collector fills earlier gaps from the NOAA station archive. The sun angle appears beside Refresh.
- **CLOUDS** shows each eligible airport's sky cover and lowest broken or overcast ceiling for the selected hour. The map freezes at the :02 collection with one report per airport observed during :40–:59 of the preceding hour. The routine :53 report wins, then the latest routine METAR, then a SPECI. Late reports leave the map unchanged. CURRENT still waits until :05 for any fallback to :53. Nearby station markers can overlap.
- **RADAR** uses native KMPX Level II lowest-tilt scans and a two-hour timeline.
- **SATELLITE** shows only True Color, which requires daylight. The last 24 available source images are retained.
- **FORECAST** shows the NWS Hopkins day/night text forecast, including falling-temperature arrows and targets. The NWS point API backs up both MapClick formats.
- **NBM** shows seven days and seven nights of model guidance for the single grid cell nearest Hopkins (44.9244, -93.4140). Periods follow the 00/12 UTC low/high windows. Summaries compare both halves of each period. Cloud levels use the modeled ceiling or cloud base when available through hour 84. Low is below 6,500 ft AGL, mid-level is 6,500–20,000 ft and high is above 20,000 ft. Winds compare the two halves of each period. Precipitation chances round to the nearest 10 percentage points. Amounts use non-overlapping model accumulations in inches, with water equivalent kept separate from snowfall depth.
- **AIR Q** uses prepared Minnesota maps from EPA AirNow’s latest and 24-hour combined AQI contour layers. Each source hour appears after its image loads.

## Background updates

`weather-lab` serves the pages and prepared data. The private `weather-collector` service prepares data while the site is closed. Five Cloud Scheduler tasks are required:

| Task | Endpoint |
|---|---|
| weather-live-metar-clouds | /collect/metar-clouds |
| weather-live-radar | /collect/radar-KMPX |
| weather-live-satellite | /collect/satellite |
| weather-live-forecast | /collect/forecast (NWS text) |
| weather-live-air-quality | /collect/air-quality |

The radar job runs every minute. Between the five-minute satellite updates it also checks the True Color listing in parallel and saves only a new latest frame. The satellite job still fills gaps in the 24-frame loop and refreshes boundaries. The visible satellite page checks the prepared list every 15 seconds. The timestamp is the source observation time, which precedes publication.

The same minute tick checks NOAA for a new hourly NBM run. The collector reads indexed GRIB ranges, decodes just the Hopkins value per field, and resumes partial runs on the next tick. A spare period covers rollover while a new run is pending. Only 14 periods go to the browser. The timestamp is model initialization in Central time.

Airport reports for CURRENT and CLOUDS are checked every two minutes, with an additional check at :05. The forecast collector runs every 15 minutes. The visible forecast refreshes a minute after each quarter hour. Expired periods drop off locally, including when the page wakes up. Page views read saved objects without triggering collection.

## Operate

See [the release instructions](DEPLOYMENT.md) for one-time setup and automatic GitHub deployments.

Pause obsolete schedules and detach unused revision URLs:

```bash
python3 cleanup_weather_jobs.py --apply --pause-obsolete --untag-unused
```

Without `--apply`, cleanup is a preview. Cleanup verifies the prepared CLOUDS loop, required job targets, service accounts and enabled states. It pauses verified obsolete Weather Lab schedules and exact duplicates of the required schedules. Current/latest deployment revisions and tags referenced by remaining schedules are protected.

See [DEPLOYMENT.md](DEPLOYMENT.md) for release details and [THIRD_PARTY.md](THIRD_PARTY.md) for software/data credits.

## Verify

```bash
python3 -m pytest -q
for test in tests/*.test.js; do node "$test" || exit; done
```

`verify_weather_release.py https://weather-lab.cloud.run --all-products` checks CURRENT, CLOUDS, imagery and the other retained products. `metar_history.py` retains the bounded official archive reader used by map recovery. `data-lifecycle.json` and `extend_satellite_lifecycle.py` document and preserve the weather bucket's existing retention rules.
