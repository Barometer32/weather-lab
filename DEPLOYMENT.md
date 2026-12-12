# Weather Lab deployment

This repository updates the existing project `weather-lab-rebuild-261208` in `us-central1`. Its two Cloud Run services are `weather-lab` and `weather-collector`. It reuses the existing image repository, builder/service accounts, IAM policy, data bucket and billing link.

Use a clean checkout and authenticated Google Cloud Shell:

```bash
bash release-plots.sh
```

The release validates service identities and existing schedule targets before building. It stages and checks the website, updates the collector and waits for the existing schedules to prepare weather data. Website traffic changes only after the staged pages and prepared products pass.

After verifying the live website, the release removes verified obsolete Weather Lab schedules, unused Cloud Run revisions, and saved LAMP and NBM forecasts.

## Return the December 12 East recovery deployment to Central

Use a clean checkout of the migration commit in authenticated Cloud Shell. Keep
the session open through the final verification.

```bash
python3 -Bu move_to_central.py
```

This one-time migration targets the known metar05 image by digest. It stops
if East has a different release. Both Central services reuse their existing
configuration and shared weather bucket. The five existing Central schedules
keep their timing and identity. The script checks successful POST requests
in the new collector revision, the website assets, 13 populated CURRENT rows,
CLOUDS, both radar and satellite products, FORECAST and AIR Q.

The custom URL can briefly be unavailable while its East mapping is released
and recreated in Central. The script checks a unique public request in the
Central revision logs. Handled failures trigger an attempt to restore the
previous routes and job targets. The East services are retained. Reclaiming
the domain is not guaranteed. If interrupted, use the direct URLs printed at
startup and inspect both mappings before changing either. Running the script
again after a successful move only verifies Central. The script leaves both
the US image repository and the existing data bucket in place.

## Cleanup without deployment

```bash
python3 cleanup_weather_jobs.py --apply --pause-obsolete --untag-unused
```

The cleanup checks the five required schedules for CURRENT and CLOUDS, radar, satellite, the NWS text forecast, and air quality. It pauses obsolete or duplicate schedules after verifying their Weather Lab name, collector URL, POST method, OIDC audience, and service account. A duplicate must match the required schedule's timing, target, and retry policy. Each candidate and required schedule is reread before the change.

Unused revision tags are detached from the website and collector. This preserves traffic allocations, rollback versions, and tags referenced by scheduled jobs. Omitting `--apply` previews the changes. Set `WEATHER_LAB_PROJECT` to operate on another Weather Lab project.
