"""Stage the forecast UI on the verified Central website. Leave the collector intact."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tarfile
import tempfile

from move_to_central import (CENTRAL, IMAGE, PROJECT, REGION, SITE, WEB, active, cloud,
                             ready, require, retry, service, traffic)
from verify_weather_release import check_layout, read, read_bytes

ASSETS = ("app.js", "sun-angle.js", "prepared-data.js")


def build(tag, work):
    # Use the current immutable image and append only the four website files.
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
    layer = work/"forecast.tar"
    with tarfile.open(layer, "w") as archive:
        for name in ("index.html", *ASSETS):
            archive.add("static/"+name, arcname="app/static/"+name)
    repository = IMAGE.split("@")[0]
    target = repository+":"+tag
    subprocess.run([crane, "append", "-b", IMAGE, "-f", str(layer), "-t", target], env=env, check=True)
    digest = subprocess.check_output([crane, "digest", target], text=True, env=env).strip()
    require(digest.startswith("sha256:") and len(digest) == 71, "Unexpected image digest")
    return repository+"@"+digest


def verify(base):
    check_layout(base)
    for asset in ASSETS:
        path = "static/"+asset
        require(read_bytes(base, "/"+path+"?v=forecast-clock-v1") == Path(path).read_bytes(),
                "Waiting for updated "+asset)
    snapshot = json.loads(read(base, "/api/forecast"))
    now = datetime.now(timezone.utc)
    checked = datetime.fromisoformat(snapshot["checkedAt"].replace("Z", "+00:00"))
    first = snapshot["periods"][0]
    require(not snapshot.get("stale") and now-checked < timedelta(minutes=15), "Forecast check delayed")
    require(datetime.fromisoformat(first["endTime"].replace("Z", "+00:00")) > now, "Forecast expired")
    print(base, first["name"], "NWS issued", snapshot["updatedAt"], "checked", snapshot["checkedAt"])


def main():
    require(__debug__ and PROJECT == "weather-lab-rebuild-261208" and REGION == "us-central1",
            "Expected the Weather Lab Central project")
    os.chdir(Path(__file__).resolve().parent)
    original = active(service(WEB, REGION))
    current = cloud("run", "revisions", "describe", original, CENTRAL)
    if current["status"]["imageDigest"] != IMAGE:
        verify(SITE)
        print("The website already has the forecast update. No changes.")
        return
    print("Preserving", original, "for rollback")
    tag = "forecast-"+secrets.token_hex(5)
    with tempfile.TemporaryDirectory() as work:
        image = build(tag, Path(work))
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
    print("VERIFIED: Forecast update live on", SITE, revision)


if __name__ == "__main__":
    main()
