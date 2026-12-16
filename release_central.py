"""Deploy a tested immutable image to the existing Central services only."""
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from move_to_central import (CENTRAL, COLLECTOR, IMAGE, PROJECT, REGION, SITE, WEB,
                             active, cloud, require, retry, service, traffic)
from verify_weather_release import check_hourly, check_layout, check_products, read, read_bytes


def verify(url):
    check_layout(url)
    assets = re.findall(r'(?:src|href)="(/static/[^"]+\.(?:js|css)(?:\?[^"]*)?)"', read(url, "/"))
    require(assets, "No site assets")
    for asset in assets:
        path = urlsplit(asset).path.lstrip("/")
        require(".." not in path.split("/") and read_bytes(url, asset) == Path(path).read_bytes(),
                "Asset not ready "+path)
    check_hourly(url)
    check_products(url)


def deploy(image):
    require(__debug__ and REGION == "us-central1" and PROJECT == "weather-lab-rebuild-261208",
            "Wrong project or region")
    require(re.fullmatch(re.escape(IMAGE.split("@")[0])+r"@sha256:[0-9a-f]{64}", image),
            "Expected immutable Weather Lab image")
    tag = "release-"+os.environ["GITHUB_SHA"][:12]+"-"+os.environ["GITHUB_RUN_ATTEMPT"]
    require(re.fullmatch(r"release-[0-9a-f]{12}-[0-9]+", tag), "Unexpected release tag")
    names = (WEB, COLLECTOR)
    before = {n: active(service(n, REGION)) for n in names}
    print("Previous revisions", before)
    revisions = {n: n+"-"+tag for n in names}
    for n in names:
        extra = ["--tag="+tag] if n == WEB else []
        cloud("run", "services", "update", n, CENTRAL, "--image="+image, "--no-traffic",
              "--revision-suffix="+tag, *extra, write=True)
        status = service(n, REGION)["status"]
        require(status["latestReadyRevisionName"] == revisions[n], "Revision not ready for "+n)
        if n == WEB:
            preview = next(t["url"] for t in status["traffic"]
                           if t.get("tag") == tag and t.get("revisionName") == revisions[n])
            retry("Checking candidate HTML", lambda: check_layout(preview))
    changes = []
    try:
        for n in (COLLECTOR, WEB):
            require(active(service(n, REGION)) == before[n], "Concurrent traffic change for "+n)
            changes.append(n)
            traffic(n, revisions[n])
            require(active(service(n, REGION)) == revisions[n], "Traffic not ready for "+n)
            if n == COLLECTOR:
                retry("Checking candidate and prepared data", lambda: verify(preview), 8, 10)
        retry("Checking public site", lambda: verify(SITE), 5, 8)
    except BaseException:
        for n in reversed(changes):
            try:
                if active(service(n, REGION)) == revisions[n]:
                    traffic(n, before[n])
                    require(active(service(n, REGION)) == before[n], "Check traffic")
                    print("Restored", before[n])
            except Exception as err:
                print("Check recovery for", n, before[n], err)
        raise
    finally:
        try:
            cloud("run", "services", "update-traffic", WEB, CENTRAL, "--remove-tags="+tag, write=True)
        except Exception:
            print("Preview tag still present", tag)
    print("VERIFIED", SITE, revisions)


if __name__ == "__main__":
    deploy(sys.argv[1])
