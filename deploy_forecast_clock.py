"""Stage the forecast UI on the verified Central website. Set only its forecast schedule."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tarfile
import tempfile

from cleanup_weather_jobs import owned
from configure_live_jobs import FORECAST_SCHEDULE
from move_to_central import (CENTRAL, COLLECTOR, LOCATION, IMAGE, PROJECT, REGION, SITE, WEB, active, cloud,
                             ready, require, retry, service, traffic)
from verify_weather_release import check_layout, read, read_bytes

ASSETS = ("app.js", "sun-angle.js", "prepared-data.js")


def build(tag, work, base=IMAGE, *, files=None):
    # Overlay a fixed release file list on the current immutable image.
    crane = shutil.which("crane")
    if not crane:
        env = dict(os.environ, GOBIN=str(work), GOMODCACHE=str(work/"modules"),
                   GOCACHE=str(work/"cache"), GOFLAGS="-modcacherw")
        subprocess.run(["go", "install", "github.com/google/go-containerregistry/cmd/crane@v0.20.6"],
                       env=env, check=True)
        crane = str(work/"crane")
    config = work/"docker"
    config.mkdir()
    (config/"config.json").write_text('{"credHelpers":{"us-docker.pkg.dev":"gcloud"}}')
    env = dict(os.environ, DOCKER_CONFIG=str(config))
    layer = work/"overlay.tar"
    with tarfile.open(layer, "w") as archive:
        for path in files or ["static/"+name for name in ("index.html", *ASSETS)]:
            archive.add(path, arcname="app/"+path)
    repository = IMAGE.split("@")[0]
    target = repository+":"+tag
    subprocess.run([crane, "append", "-b", base, "-f", str(layer), "-t", target], env=env, check=True)
    digest = subprocess.check_output([crane, "digest", target], text=True, env=env).strip()
    require(digest.startswith("sha256:") and len(digest) == 71, "Unexpected image digest")
    return repository+"@"+digest


def verify(base):
    check_layout(base)
    for asset in ASSETS:
        path = "static/"+asset
        require(read_bytes(base, "/"+path+"?v=forecast-clock-v2") == Path(path).read_bytes(),
                "Waiting for updated "+asset)
    snapshot = json.loads(read(base, "/api/forecast"))
    now = datetime.now(timezone.utc)
    checked = datetime.fromisoformat(snapshot["checkedAt"].replace("Z", "+00:00"))
    first = snapshot["periods"][0]
    require(not snapshot.get("stale") and now-checked < timedelta(minutes=35), "Forecast check delayed")
    require(datetime.fromisoformat(first["endTime"].replace("Z", "+00:00")) > now, "Forecast expired")
    print(base, first["name"], "NWS issued", snapshot["updatedAt"])


def set_forecast_schedule():
    name = "weather-live-forecast"
    collector = service(COLLECTOR, REGION)["status"]["url"]
    def schedule():
        job = cloud("scheduler", "jobs", "describe", name, LOCATION)
        require(job["state"] == "ENABLED" and owned(job, collector)
                and job["httpTarget"]["uri"] == collector+"/collect/forecast",
                "Unexpected forecast job. No schedule changes.")
        return job["schedule"]

    previous = schedule()
    if previous != FORECAST_SCHEDULE:
        require(previous == "*/5 * * * *", "Unexpected forecast cadence. No schedule changes.")
        cloud("scheduler", "jobs", "update", "http", name, LOCATION,
              "--schedule="+FORECAST_SCHEDULE, write=True)
        require(schedule() == FORECAST_SCHEDULE, "Unable to confirm forecast schedule")
    print("Verified forecast collection every 15 minutes.")


def main():
    require(__debug__ and PROJECT == "weather-lab-rebuild-261208" and REGION == "us-central1",
            "Expected the Weather Lab Central project")
    os.chdir(Path(__file__).resolve().parent)
    original = active(service(WEB, REGION))
    current = cloud("run", "revisions", "describe", original, CENTRAL)
    base = current["status"]["imageDigest"]
    if base != IMAGE:
        # The previous forecast-only release may already be live. Preserve its
        # image and accept it only after identifying the expected public assets.
        html = read(SITE, "/")
        if "/static/app.js?v=forecast-clock-v2" in html:
            verify(SITE)
            set_forecast_schedule()
            print("VERIFIED: Forecast update already live.")
            return
        require(original.startswith(WEB+"-forecast-")
                and base.startswith(IMAGE.split("@")[0]+"@sha256:")
                and "/static/app.js?v=forecast-clock-v1" in html,
                "Unexpected release. Website left unchanged.")
    print("Preserving", original, "for rollback")
    tag = "forecast-"+secrets.token_hex(5)
    with tempfile.TemporaryDirectory() as work:
        image = build(tag, Path(work), base)
    cloud("run", "services", "update", WEB, CENTRAL, "--image="+image,
          "--no-traffic", "--tag="+tag, "--revision-suffix="+tag, write=True)
    revision = WEB+"-"+tag
    candidate = cloud("run", "revisions", "describe", revision, CENTRAL)
    require(ready(candidate) and candidate["status"]["imageDigest"] == image, "Revision not ready")
    preview = next(t["url"] for t in service(WEB, REGION)["status"]["traffic"]
                   if t.get("tag") == tag and t["revisionName"] == revision)
    retry("Preview", lambda: verify(preview))
    require(active(service(WEB, REGION)) == original, "Website changed while staging")
    try:
        traffic(WEB, revision)
        retry("Public forecast", lambda: verify(SITE), 10)
        require(active(service(WEB, REGION)) == revision, "Unexpected website revision")
    except BaseException:
        if active(service(WEB, REGION)) == revision:
            traffic(WEB, original)
            print("Rolled back to", original)
        raise
    set_forecast_schedule()
    print("VERIFIED: Forecast update live on", SITE, revision)


if __name__ == "__main__":
    main()
