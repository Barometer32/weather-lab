"""Deploy a tested immutable image to the existing Central services only."""
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from move_to_central import (CENTRAL, COLLECTOR, IMAGE, PROJECT, REGION, SITE, WEB,
                             active, cloud, ready, require, retry, service, traffic)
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
    changes = []
    try:
        for n in names:
            extra = ["--tag="+tag] if n == WEB else []
            cloud("run", "services", "update", n, CENTRAL, "--image="+image, "--no-traffic",
                  "--revision-suffix="+tag, *extra, write=True)
            # The service's latestReadyRevisionName can still identify the serving
            # revision. Inspect the exact zero-traffic revision we just created.
            def check_revision(name=n):
                revision = cloud("run", "revisions", "describe", revisions[name], CENTRAL)
                require(ready(revision), "Revision not ready for "+name)
                require(revision["status"].get("imageDigest") == image, "Unexpected image for "+name)
            retry("Checking "+revisions[n], check_revision)
            if n == WEB:
                def candidate():
                    return next(t["url"] for t in service(WEB, REGION)["status"]["traffic"]
                                if t.get("tag") == tag and t.get("revisionName") == revisions[WEB])
                preview = retry("Waiting for preview route", candidate)
                retry("Checking candidate HTML", lambda: check_layout(preview))
        for n in (COLLECTOR, WEB):
            require(active(service(n, REGION)) == before[n], "Concurrent traffic change for "+n)
            changes.append(n)
            traffic(n, revisions[n])
            retry("Checking traffic for "+n, lambda: require(
                active(service(n, REGION)) == revisions[n], "Traffic not ready for "+n))
            if n == COLLECTOR:
                # Allow a full five-minute scheduler interval for the first local AQI.
                retry("Checking candidate and prepared data", lambda: verify(preview), 38, 10)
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
            previews = [t["tag"] for t in service(WEB, REGION)["status"]["traffic"]
                        if t.get("tag") and not t.get("percent")
                        and re.fullmatch(r"release-[0-9a-f]{12}-[0-9]+", t["tag"])
                        and t.get("revisionName") == WEB+"-"+t["tag"]
                        and t["tag"] in (tag, "release-8990cc637763-1")]
            if previews:
                cloud("run", "services", "update-traffic", WEB, CENTRAL, "--remove-tags="+",".join(previews), write=True)
        except Exception:
            print("Preview tag still present", tag)
    print("VERIFIED", SITE, revisions)


if __name__ == "__main__":
    deploy(sys.argv[1])
