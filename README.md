# Weather Lab

Personal weather site: https://weather-lab.cloud.run

Current project: `weather-lab-rebuild-261208`, region `us-central1`.
GitHub branch: `experimental-airport-plots`.

## Current pages

- **CURRENT** opens first and loads a compact snapshot of the latest complete KMSP, KFCM, and KMIC average and the 12 hours before it. The collector fills earlier gaps from the NOAA station archive. The sun angle appears beside Refresh.
- **CLOUDS** shows each eligible airport's sky cover and lowest broken or overcast ceiling for the selected hour. Both views prefer each airport's routine :53 METAR and wait until five minutes past the hour before using the newest official report stamped from :50 through exactly :00. Nearby station markers can overlap.
- **PLOTS** uses the same four hourly Upper Midwest frames as CLOUDS. Each layer shows one value per reporting airport at its coordinates, including KCFE. Close labels may overlap. Wind arrows point downwind. Current WX uses METAR codes with a description on tap. Ceiling labels show the lowest BKN/OVC base in rounded thousands of feet AGL with decimals below 1,000 ft. A dot means no ceiling or no present weather on the respective layer. VV means obscured sky and ? means unavailable.
- **RADAR** uses native KMPX Level II lowest-tilt scans and a two-hour timeline.
- **SATELLITE** defaults to True Color and also offers NT Microphysics. The last 24 available source images are retained.
- **FORECAST** shows the NWS Hopkins day/night text forecast, including falling-temperature arrows and targets.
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

Airport reports for CURRENT, CLOUDS and PLOTS are checked every two minutes, with an additional check at :05. The forecast collector runs every 15 minutes. The visible forecast refreshes a minute after each quarter hour. Expired periods drop off locally, including when the page wakes up. Page views read saved objects without triggering collection.

## Operate

To deploy the airport plots update from the Central forecast-clock-v2 release, use an authenticated Cloud Shell checkout.

```bash
python3 -Bu deploy_airport_plots.py
```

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
