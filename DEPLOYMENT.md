# Weather Lab deployment

This repository updates the existing project `weather-lab-261105-184200-1a9b` in `us-central1`. Its two Cloud Run services are `weather-lab` and `weather-collector`. It reuses the existing image repository, builder/service accounts, IAM policy, data bucket and billing link.

Use a clean checkout and authenticated Google Cloud Shell:

```bash
bash release-plots.sh
```

The release validates service identities and existing schedule targets before building. It stages and checks the website, updates the collector and waits for the existing schedules to prepare weather data. Website traffic changes only after the staged pages and prepared products pass.

After verifying the live website, the release removes verified obsolete Weather Lab schedules, unused Cloud Run revisions, and saved LAMP and NBM forecasts.

## Cleanup without deployment

```bash
python3 cleanup_weather_jobs.py --apply --old-revisions
```

The cleanup is scoped to the Weather Lab project and region. It preserves schedules targeting METAR PLOTS and CLOUDS, radar, satellite, text forecast, and air quality. Other HTTP schedules qualify for removal only when their Weather Lab name, collector URL, POST method, OIDC audience and service account verify ownership. Each candidate and required schedule is reread immediately before deletion. Configuration changes stop cleanup.

Old deployment versions are deleted only after verifying their service's traffic assignments. Versions serving traffic, latest created/ready versions and tags referenced by remaining schedules are protected. Old tags are removed while preserving the current traffic percentages. Current/latest versions cannot all be deleted because Cloud Run requires them. Container registry images, weather data, credentials and billing are outside this cleanup.
