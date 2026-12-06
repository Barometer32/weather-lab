#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

project=weather-lab-live-261204
region=us-central1
site=https://weather-lab.cloud.run
repo=https://github.com/Barometer32/weather-lab.git
run=(--project="$project" --region="$region")
scheduler=(--project="$project" --location="$region")
export CLOUDSDK_BILLING_QUOTA_PROJECT="$project"

image="$(gcloud run services describe weather-lab "${run[@]}" \
  --format='value(spec.template.spec.containers[0].image)')"
base="${image%%@*}"
base="${base%:*}"
case "$base" in
  "$region-docker.pkg.dev/$project/"*) ;;
  *) printf 'Unexpected Weather Lab image repository: %s\n' "$base" >&2; exit 1 ;;
esac

old_collector="$(gcloud run services describe weather-collector "${run[@]}" --format=json |
  python3 -c 'import json, sys; print(next(t["revisionName"] for t in json.load(sys.stdin)["status"]["traffic"] if t.get("percent")==100))')"
commit="$(git rev-parse HEAD)"
tag="radar-$(date -u +%m%d%H%M%S)"
image="$base:$tag"
gcloud builds submit "$repo" "${run[@]}" --git-source-revision="$commit" \
  --tag="$image" --default-buckets-behavior=regional-user-owned-bucket

gcloud run services update weather-lab "${run[@]}" --image="$image" --tag="$tag" --no-traffic
candidate="$(gcloud run services describe weather-lab "${run[@]}" --format=json |
  python3 -c 'import json, sys; print(next(t["url"] for t in json.load(sys.stdin)["status"]["traffic"] if t.get("tag")==sys.argv[1]))' "$tag")"
python3 verify_weather_release.py "$candidate" --layout-only

gcloud run services update weather-collector "${run[@]}" --image="$image" --revision-suffix="$tag" --no-traffic
collector_switched=false
restore_collector() {
  if [[ "$collector_switched" == true ]]; then
    gcloud run services update-traffic weather-collector "${run[@]}" --to-revisions="$old_collector=100"
  fi
}
trap restore_collector EXIT
collector_switched=true
gcloud run services update-traffic weather-collector "${run[@]}" --to-revisions="weather-collector-$tag=100"
gcloud scheduler jobs run weather-live-radar "${scheduler[@]}"

ready=false
for attempt in {1..18}; do
  if python3 verify_weather_release.py "$candidate" --radar-only; then
    ready=true
    break
  fi
  printf 'Waiting for completed radar products (%s/18)…\n' "$attempt"
  sleep 10
done
[[ "$ready" == true ]] || exit 1
gcloud run services update-traffic weather-lab "${run[@]}" --to-tags="$tag=100"
collector_switched=false
python3 verify_weather_release.py "$site" --radar-only
