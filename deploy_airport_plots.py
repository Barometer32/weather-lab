"""Release airport plots on the existing two Central services, without modifying schedules."""
import os
from pathlib import Path
import secrets
import tempfile

from deploy_forecast_clock import build
from move_to_central import (CENTRAL, COLLECTOR, IMAGE, LOCATION, PROJECT, REGION, SITE, WEB,
                             active, cloud, jobs, ready, require, retry, service, traffic)
from verify_weather_release import check_hourly, check_layout, read, read_bytes

ASSETS = ("airport-plots.js", "app.js", "default-views.js", "map-fullscreen.js",
          "metar-views.js", "style.css", "sun-angle.js")
FILES = ("app.py", "metar_clouds.py", "static/index.html", *("static/"+name for name in ASSETS))


def verify_assets(base):
    check_layout(base)
    for name in ASSETS:
        path = "static/"+name
        require(read_bytes(base, "/"+path+"?v=airport-plots-v1") == Path(path).read_bytes(),
                "Waiting for "+name)


def digest(revision):
    item = cloud("run", "revisions", "describe", revision, CENTRAL)
    require(ready(item), "Revision is not ready "+revision)
    return item["status"]["imageDigest"]


def stage(name, tag, image):
    extra = ["--tag="+tag] if name == WEB else []
    cloud("run", "services", "update", name, CENTRAL, "--image="+image, "--no-traffic",
          "--revision-suffix="+tag, *extra, write=True)
    revision = name+"-"+tag
    require(digest(revision) == image, "Unexpected image for "+revision)
    return revision


def release(before, tag, image):
    web = stage(WEB, tag, image)
    preview = next(t["url"] for t in service(WEB, REGION)["status"]["traffic"]
                   if t.get("tag") == tag and t["revisionName"] == web)
    retry("Preview assets", lambda: verify_assets(preview))
    collector = stage(COLLECTOR, tag, image)
    changes = []

    def promote(name, revision):
        require(active(service(name, REGION)) == before[name], "Traffic changed while staging "+name)
        changes.append((name, revision))
        traffic(name, revision)
        require(active(service(name, REGION)) == revision, "Unexpected traffic for "+name)

    try:
        promote(COLLECTOR, collector)
        cloud("scheduler", "jobs", "run", "weather-live-metar-clouds", LOCATION, write=True)
        # Only the new collector can write a v2 loop. The web fallback can
        # decode older raw reports but never claims to have a v2 loop.
        retry("Preparing four PLOTS hours", lambda: check_hourly(preview), 36, 5)
        promote(WEB, web)
        retry("Live assets", lambda: verify_assets(SITE), 10)
        retry("Live reports", lambda: check_hourly(SITE), 10)
    except BaseException:
        for name, revision in reversed(changes):
            try:
                if active(service(name, REGION)) == revision:
                    traffic(name, before[name])
                    print("Restored", before[name])
            except Exception as error:
                print("Check rollback for", name, "previous revision", before[name], error)
        raise


def main():
    require(__debug__ and PROJECT == "weather-lab-rebuild-261208" and REGION == "us-central1",
            "Expected Weather Lab Central with Python assertions enabled")
    os.chdir(Path(__file__).resolve().parent)
    services = {name: service(name, REGION) for name in (WEB, COLLECTOR)}
    before = {name: active(row) for name, row in services.items()}
    jobs([services[COLLECTOR]["status"]["url"]])
    html = read(SITE, "/")
    if 'id="tab-plots"' in html:
        verify_assets(SITE)
        check_hourly(SITE)
        print("VERIFIED: PLOTS already live at", SITE)
        return
    base = digest(before[WEB])
    require(before[WEB].startswith(WEB+"-forecast-") and "/static/app.js?v=forecast-clock-v2" in html
            and base.startswith(IMAGE.split("@")[0]+"@sha256:") and digest(before[COLLECTOR]) == IMAGE,
            "Unexpected starting release. No changes made. Active revisions "+str(before))
    print("Keeping previous revisions for rollback", before)
    tag = "plots-"+secrets.token_hex(5)
    with tempfile.TemporaryDirectory() as work:
        image = build(tag, Path(work), base, files=FILES)
    release(before, tag, image)
    print("VERIFIED: PLOTS is live at", SITE, tag)


if __name__ == "__main__":
    main()
