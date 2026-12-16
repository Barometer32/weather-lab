"""Switch the two Central services back from PLOTS without rebuilding them."""
from pathlib import Path
import re
from urllib.parse import urlsplit

from move_to_central import (WEB, COLLECTOR, PROJECT, REGION, CENTRAL, LOCATION, SITE, IMAGE,
                             active, cloud, jobs, ready, require, retry, service, traffic)
from verify_weather_release import check_layout, check_hourly, read, read_bytes

ROOT = Path(__file__).resolve().parent
ORIGINAL_COLLECTOR = "weather-collector-central-3039bdabaf"


def verify_web(url):
    check_layout(url)
    for file in ("app.js", "metar-views.js", "style.css"):
        path = "static/" + file
        require(read_bytes(url, "/" + path) == (ROOT/path).read_bytes(), "Unexpected " + file)


def previous_web(row):
    for route in row["status"]["traffic"]:
        tag = route.get("tag", "")
        if not re.fullmatch(r"forecast-[0-9a-f]{10}", tag):
            continue
        url = route.get("url", "")
        if (route["revisionName"] != WEB+"-"+tag or urlsplit(url).scheme != "https"
                or not (urlsplit(url).hostname or "").endswith(".run.app")):
            continue
        if "/static/app.js?v=forecast-clock-v2" in read(url, "/"):
            verify_web(url)
            return route["revisionName"], url
    raise RuntimeError("Prior forecast-clock-v2 preview unavailable. No traffic changed.")


def restore():
    require(__debug__ and PROJECT == "weather-lab-rebuild-261208" and REGION == "us-central1",
            "Expected Weather Lab in Central with assertions enabled")
    services = {n: service(n, REGION) for n in (WEB, COLLECTOR)}
    before = {n: active(s) for n, s in services.items()}
    jobs([services[COLLECTOR]["status"]["url"]])
    if before[WEB].startswith(WEB+"-forecast-") and before[COLLECTOR] == ORIGINAL_COLLECTOR:
        verify_web(SITE)
        retry("Checking hourly reports", lambda: check_hourly(SITE), 36, 5)
        return
    suffix = before[WEB][len(WEB)+1:]
    require(re.fullmatch(r"plots-[0-9a-f]{10}", suffix) and before[WEB] == WEB+"-"+suffix
            and before[COLLECTOR] in (COLLECTOR+"-"+suffix, ORIGINAL_COLLECTOR),
            "Unexpected production versions. No changes made. "+str(before))
    target, preview = previous_web(services[WEB])
    collector = cloud("run", "revisions", "describe", ORIGINAL_COLLECTOR, CENTRAL)
    require(ready(collector) and collector["status"]["imageDigest"] == IMAGE,
            "Original collector is unavailable or changed. No traffic changed.")
    changed = []

    def switch(name, dest):
        require(active(service(name, REGION)) == before[name], "Traffic changed for "+name)
        if before[name] != dest:
            print("Switching", name, "from", before[name], "to", dest)
            changed.append((name, dest))
            traffic(name, dest)
            require(active(service(name, REGION)) == dest, "Traffic check failed for "+name)

    try:
        switch(COLLECTOR, ORIGINAL_COLLECTOR)
        cloud("scheduler", "jobs", "run", "weather-live-metar-clouds", LOCATION, write=True)
        retry("Preparing original CLOUDS feed", lambda: check_hourly(preview), 40, 5)
        switch(WEB, target)
        retry("Checking public site", lambda: verify_web(SITE), 12)
        retry("Checking public data", lambda: check_hourly(SITE), 12)
    except BaseException:
        for name, rev in reversed(changed):
            try:
                if active(service(name, REGION)) == rev:
                    traffic(name, before[name])
            except Exception as err:
                print("Check recovery for", name, before[name], err)
        raise
    routes = service(WEB, REGION)["status"]["traffic"]
    if any(r.get("tag") == suffix and r["revisionName"] == before[WEB] for r in routes):
        cloud("run", "services", "update-traffic", WEB, CENTRAL, "--remove-tags="+suffix, write=True)
        require(active(service(WEB, REGION)) == target, "Check production traffic")


if __name__ == "__main__":
    restore()
    print("VERIFIED: Original six tabs live at", SITE)
