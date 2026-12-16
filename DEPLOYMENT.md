# Weather Lab deployment

Production uses `weather-lab` and `weather-collector` in `weather-lab-rebuild-261208`, region `us-central1`. The release branch is `experimental-airport-plots`.

## One-time setup from the PLOTS release

Run `python3 -Bu setup_releases.py` in authenticated Cloud Shell from the setup commit. It verifies the prior six-tab preview, switches the collector, waits for the original hourly feed, then switches and verifies the site. If verification fails it attempts to restore the starting traffic. It keeps the old revisions and removes only the PLOTS preview tag. It runs the existing airport job once. It does not delete data, change schedules, or touch other regions.

After restoring the site it enables IAM, IAM Credentials and STS APIs and configures a dedicated workload identity pool, GitHub provider, custom role, and keyless release account. Use `--setup-only` to repeat the access setup without switching any traffic. The publisher can update the two existing services, write images in the weather-lab-recovery repository, and act as those services' runtime identities. Code deployed to these services can exercise their existing permissions. No project-wide role is granted to the publisher. Protect write access to this public repository and its release branch. Anyone who can change the trusted workflow on the release branch can use the deployment permissions. The provider restricts GitHub tokens to the owner ID, repository ID, exact branch, workflow, hosted runner and push event.

To disable deployment access, run `python3 -Bu setup_releases.py --disable` in the setup checkout, or disable `weather-release@weather-lab-rebuild-261208.iam.gserviceaccount.com` in Cloud IAM. The site and scheduled collector use different identities.

## Publish only when requested

For a deployment, change `release/production` to a new nonempty release identifier in the final commit and start its subject with `Release Weather Lab: `. For a read-only access test, change that file and use `Check Weather Lab access: ` instead. Ordinary edits and pull requests do not deploy. Check the **Weather Lab release** Actions run for each push. The access test reads both services and makes no traffic changes.

The workflow tests the app before authentication. A release builds a container, pushes it to the existing repository, checks the revision and prepared products, and switches traffic. It attempts to restore prior traffic on errors. No schedules, data, or revisions are deleted. The old `release-plots.sh` is a historical deployment script with cleanup steps and is not used by this workflow.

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
