# Weather Lab

Personal weather site: https://weather-lab.cloud.run

Current project: `weather-lab-261105-184200-1a9b`, region `us-central1`.
GitHub branch: `rtmetar-default-20261111`.

## Current pages

- **CURRENT** opens first with the Twin Cities average of KMSP, KFCM, and KMIC, a live sun angle, and the last 12 hourly slots. It uses the same airport reports and blend as the Twin Cities point on METARS.
- **METARS** uses averaged regional plots. The 45-mile staggered grid uses equal weights for KFCM, KMIC, and KMSP at its Twin Cities center. Elsewhere, each point uses three stations within 90 miles that surround it, favoring even angles and shorter distances. The average weights nearer stations more heavily. A point is omitted when three nearby stations cannot surround it. The same routine-report stations contribute across the four-hour loop. Each plot shows Fahrenheit temperature and dewpoint and mph wind barbs. Tap a plot for source distances and weights. The header shows the live Hopkins sun angle.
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

Airport reports for CURRENT, METARS, and CLOUDS are checked every two minutes. Forecast checks every five minutes. Page views read saved objects without triggering collection.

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

`verify_weather_release.py https://weather-lab.cloud.run --all-products` checks CURRENT, METARS, CLOUDS, imagery and the other retained products. `metar_history.py` retains the bounded official archive reader used by map recovery. `data-lifecycle.json` and `extend_satellite_lifecycle.py` document and preserve the weather bucket's existing retention rules.
