# Weather Lab

Personal weather site: https://weather-lab.cloud.run

Current project: `weather-lab-261105-184200-1a9b`, region `us-central1`.
GitHub branch: `rtmetar-default-20261111`.

## Current pages

- **CURRENT** opens first. It shows the current hour and 12 previous hours of KMSP, KFCM, and KMIC averages in Central time. The collector saves the first complete set for each hour. If any of the three reports are still unavailable 15 minutes past the hour, the row is marked Missing. The sun angle appears beside Refresh.
- **METAR** shows three-airport averages on a staggered 45-mile grid. The point at the center of the KMSP, KFCM, and KMIC triangle uses the same equal-weight hourly average as CURRENT. Other grid points use inverse-distance weights from three surrounding airports within 60 miles. Use the region menu to view the Lower 48, Alaska, or Hawaii. Grid points show mean sea-level pressure when all three airports reported SLP. Select a plot to see the sources, distances, and weights for that hour.
- **CONT** shows experimental temperature, dew point, wind, and reported mean sea-level pressure contours from individual routine airport reports. The national maps use bold boundaries between 5°F, 5 mph, or 5 hPa bands. Wind symbols follow an even grid, with downwind arrows and circles for calm. An optional neighbor check screens isolated outliers when five surrounding airports agree. Areas lacking surrounding reports are blank.
- **CLOUDS** shows each eligible airport's sky cover and lowest broken or overcast ceiling for the selected hour. Nearby station markers can overlap.
- **RADAR** uses native KMPX Level II lowest-tilt scans and a two-hour timeline.
- **SATELLITE** defaults to True Color, with Day Cloud Phase and NT Microphysics. The last 24 available source images are retained.
- **FORECAST** shows the NWS Hopkins day/night text forecast, including falling-temperature arrows and targets.
- **AIR Q** uses prepared Minnesota maps from EPA AirNow’s latest and 24-hour combined AQI contour layers. Each source hour appears after its image loads.

## Background updates

`weather-lab` serves the pages and prepared data. The private `weather-collector` service prepares data while the site is closed. Five Cloud Scheduler tasks are required:

| Task | Endpoint |
|---|---|
| weather-live-metar-clouds | /collect/metar-clouds |
| weather-live-radar | /collect/radar-KMPX |
| weather-live-satellite | /collect/satellite |
| weather-live-forecast | /collect/forecast |
| weather-live-air-quality | /collect/air-quality |

Airport reports for CURRENT, METAR, and CLOUDS are checked every two minutes. Forecast checks every five minutes. Page views read saved objects without triggering collection.

## Operate

From an authenticated Cloud Shell checkout, deploy with:

```bash
bash release-plots.sh
```

Clean obsolete schedules and old deployment versions without a rebuild:

```bash
python3 cleanup_weather_jobs.py --apply --old-revisions
```

Without `--apply`, cleanup is a preview. Cleanup verifies the prepared CLOUDS loop, required job targets, service accounts and enabled states. It removes verified obsolete Weather Lab jobs and protects jobs targeting active products. Current/latest deployment revisions and tags referenced by remaining schedules are protected.

See [DEPLOYMENT.md](DEPLOYMENT.md) for release details and [THIRD_PARTY.md](THIRD_PARTY.md) for software/data credits.

## Verify

```bash
python3 -m pytest -q
for test in tests/*.test.js; do node "$test" || exit; done
```

`verify_weather_release.py https://weather-lab.cloud.run --all-products` checks CURRENT, METAR, CLOUDS, imagery and the other retained products. `metar_history.py` retains the bounded official archive reader used by map recovery. `data-lifecycle.json` and `extend_satellite_lifecycle.py` document and preserve the weather bucket's existing retention rules.
