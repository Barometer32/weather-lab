# Weather Lab

Personal weather site: https://weather-lab.cloud.run

Current project: `weather-lab-rebuild-261208`, region `us-central1`.
GitHub branch: `experimental-airport-plots`.

## Current pages

- **CURRENT** opens first and loads a compact snapshot of the latest complete KMSP, KFCM, and KMIC average and the 12 hours before it. The collector fills earlier gaps from the NOAA station archive. The local AQI sits to the left of the sun angle. Tap it for the source, category, primary pollutant and observation time.
- **CLOUDS** shows each eligible airport's sky cover and lowest broken or overcast ceiling for the selected hour. The map freezes at the :02 collection with one report per airport observed during :40–:59 of the preceding hour. The routine :53 report wins, then the latest routine METAR, then a SPECI. Late reports leave the map unchanged. CURRENT still waits until :05 for any fallback to :53. Nearby station markers can overlap.
- **RADAR** uses native KMPX Level II lowest-tilt scans and a two-hour timeline.
- **SATELLITE** shows only True Color, which requires daylight. The last 24 available source images are retained.
- **NBM** shows seven days and seven nights of model guidance for the single grid cell nearest Hopkins (44.9244, -93.4140). Periods follow the 00/12 UTC low/high windows. Summaries compare cloud cover and winds across both halves of each period. Precipitation chances round to the nearest 10 percentage points. Amounts use non-overlapping model accumulations in inches, with water equivalent kept separate from snowfall depth.

## Background updates

`weather-lab` serves the pages and prepared data. The private `weather-collector` service prepares data while the site is closed. Four Cloud Scheduler tasks are required:

| Task | Endpoint |
|---|---|
| weather-live-metar-clouds | /collect/metar-clouds |
| weather-live-radar | /collect/radar-KMPX |
| weather-live-satellite | /collect/satellite |
| weather-live-air-quality | /collect/air-quality |

The air quality job checks AirNow every five minutes. Hopkins ZIP 55343 belongs to the Twin Cities, MN reporting area. CURRENT displays the highest pollutant AQI for its latest observation hour. After three hours without a new reading the value becomes a dash.

The radar job runs every minute. Between the five-minute satellite updates it also checks the True Color listing in parallel and saves only a new latest frame. The satellite job still fills gaps in the 24-frame loop and refreshes boundaries. The visible satellite page checks the prepared list every 15 seconds. The timestamp is the source observation time, which precedes publication.

The same minute tick checks NOAA for NBM runs initialized at even hours in Hopkins (midnight, 2 AM, …, 10 PM Central). Odd-hour cycles are skipped, including during recovery. The previous complete forecast stays visible until the next eligible run is ready, even when it arrives during an odd hour. The delay notice starts two hours after the next eligible initialization. The collector reads indexed GRIB ranges, decodes just the Hopkins value per field, and resumes partial runs on the next tick. A spare period covers rollover while a new run is pending. Only 14 periods go to the browser. The timestamp is model initialization in Central time.

Airport reports for CURRENT and CLOUDS are checked every two minutes, with an additional check at :05. The visible NBM forecast checks for newly prepared guidance every 30 seconds. Expired periods drop off locally, including when the page wakes up. Page views read saved objects without triggering collection.

The retired weather-live-forecast trigger can be paused independently. Its private endpoint returns HTTP 204 without fetching data.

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
