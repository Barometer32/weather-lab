"""Move the two existing Weather Lab services back to Iowa without rebuilding."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

from cleanup_weather_jobs import ACCOUNT, PROJECT, REGION, REQUIRED, PARENT, owned
from verify_weather_release import check_layout, check_hourly, check_products, read, read_bytes

EAST = "us-east1"
WEB, COLLECTOR = "weather-lab", "weather-collector"
DOMAIN = "weather-lab.cloud.run"
SITE = "https://" + DOMAIN
IMAGE = (f"us-docker.pkg.dev/{PROJECT}/weather-lab-recovery/app@sha256:"
         "d91291456a77f17c1a1de99489642ce3f1ff59626019abdb3de0e0cf96373f2d")
MAPPING = ("beta", "run", "domain-mappings")
SCHEDULER = ("scheduler", "jobs")
LOCATION = "--location=" + REGION
CENTRAL = "--region=" + REGION


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def cloud(*args, write=False):
    command = ["gcloud", *args, "--project="+PROJECT, "--quiet"]
    if write:
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
    else:
        return json.loads(subprocess.check_output([*command, "--format=json"]))


def retry(label, action, attempts=6, delay=5):
    for attempt in range(attempts):
        try:
            return action()
        except Exception as error:
            if attempt + 1 == attempts:
                raise
            print(f"{label} ({attempt+1}/{attempts}): {error or type(error).__name__}")
            time.sleep(delay)


def ready(item):
    return any(c["type"] == "Ready" and c["status"] == "True"
               for c in item["status"]["conditions"])


def service(name, region):
    return cloud("run", "services", "describe", name, "--region="+region)


def active(row):
    routes = [t for t in row["status"]["traffic"] if t.get("percent")]
    require(len(routes) == 1 and routes[0]["percent"] == 100, "Unexpected traffic split")
    return routes[0]["revisionName"]


def mapping(region):
    rows = cloud(*MAPPING, "list", "--region="+region)
    for row in rows:
        if row["metadata"]["name"] == DOMAIN:
            require(row["spec"]["routeName"] == WEB, "The domain points to another service")
            return row
    return None


def check_mapping(region):
    row = mapping(region)
    require(row and ready(row), f"Domain not ready in {region}")
    return row


def check_site(url):
    print("Checking", url)
    check_layout(url)
    assets = re.findall(r'(?:src|href)="(/static/[^"]+\.(?:js|css)(?:\?[^"]*)?)"', read(url, "/"))
    require("/static/style.css?v=airport-plots-v1" in assets and "/static/app.js?v=airport-plots-v1" in assets,
            "Missing application assets")
    for asset in assets:
        require(".." not in urlsplit(asset).path.split("/"), "Invalid asset path")
        local = Path(__file__).parent / urlsplit(asset).path.lstrip("/")
        require(read_bytes(url, asset) == local.read_bytes(), "Unexpected asset "+asset)
    check_hourly(url, complete_current=True)
    current = json.loads(read(url, "/api/current"))
    hour = datetime.fromisoformat(current["history"][0]["hour"].replace("Z", "+00:00"))
    now = datetime.fromisoformat(current["serverTime"].replace("Z", "+00:00"))
    require(now.replace(minute=0, second=0, microsecond=0)-timedelta(hours=1) <= hour <= now,
            "CURRENT has fallen behind")
    check_products(url)


def jobs(urls):
    rows = cloud(*SCHEDULER, "list", LOCATION)
    indexed = {row["name"]: row for row in rows}
    targets = {}
    for name, endpoint in REQUIRED.items():
        row = indexed[PARENT+name]
        matches = [url for url in urls if owned(row, url)
                   and row["httpTarget"]["uri"] == url+"/collect/"+endpoint]
        require(row["state"] == "ENABLED" and len(matches) == 1, "Unexpected job "+name)
        targets[name] = matches[0]
    return targets


def set_target(name, url):
    cloud(*SCHEDULER, "update", "http", name, LOCATION,
          "--uri="+url+"/collect/"+REQUIRED[name], "--oidc-service-account-email="+ACCOUNT,
          "--oidc-token-audience="+url, write=True)


def verify_posts(revision):
    rows = cloud("logging", "read",
                 f'resource.type="cloud_run_revision" AND resource.labels.location="{REGION}" '
                 f'AND resource.labels.revision_name="{revision}" AND httpRequest.requestMethod="POST"',
                 "--freshness=15m", "--limit=100", "--order=desc")
    latest = {}
    for row in rows:
        request = row["httpRequest"]
        latest.setdefault(urlsplit(request["requestUrl"]).path, request["status"])
    missing = [endpoint for endpoint in REQUIRED.values() if latest.get("/collect/"+endpoint) != 200]
    require(not missing, "Waiting for successful Central POSTs for "+", ".join(missing))
    print("All five collector paths returned HTTP 200 in", revision)


def confirm_route(url, revision):
    marker = "weather-check-"+secrets.token_hex(8)
    # Reuse one unique marker so the next poll sees delayed logs from this check.
    retry("Checking route to "+revision, lambda: probe(url, revision, marker), 18)


def probe(url, revision, marker):
    with urlopen(Request(url+"/api/current", headers={"User-Agent": marker}), timeout=12) as response:
        require(json.load(response)["history"][0]["available"], "No current observation")
    rows = cloud("logging", "read",
                 f'resource.type="cloud_run_revision" AND resource.labels.location="{REGION}" '
                 f'AND resource.labels.revision_name="{revision}" AND httpRequest.status=200 '
                 f'AND httpRequest.userAgent:"{marker}"', "--freshness=5m", "--limit=1")
    require(rows, "Waiting for the Central request log")


def preflight(services):
    buckets = set()
    for name in (WEB, COLLECTOR):
        for region in (EAST, REGION):
            row = services[name, region]
            revision = active(row)
            template = row["spec"]["template"]["spec"]
            container, = template["containers"]
            env = {v["name"]: v.get("value") for v in container.get("env", [])}
            buckets.add(env.get("WEATHER_DATA_BUCKET"))
            if region == EAST:
                live = cloud("run", "revisions", "describe", revision, "--region="+region)
                require(ready(live) and live["status"].get("imageDigest") == IMAGE,
                        "East release changed, refusing to replace it: "+revision)
            else:
                source = services[name, EAST]["spec"]["template"]["spec"]
                require(template.get("serviceAccountName") == source.get("serviceAccountName"),
                        "Service accounts differ for "+name)
                for key in ("command", "args"):
                    require(container.get(key) == source["containers"][0].get(key),
                            "Different entrypoint for "+name)
    require(len(buckets) == 1 and all(buckets), "Expected one shared data bucket")
    bucket = "gs://"+buckets.pop()
    print("Preserving shared weather data in", bucket)
    try:
        details = cloud("storage", "buckets", "describe", bucket)
        print("Existing bucket location:", details.get("location", "unknown"))
    except subprocess.CalledProcessError:
        print("Bucket location unavailable. Verifying access through the running services.")
    annotations = services[COLLECTOR, REGION]["metadata"].get("annotations", {})
    policy = cloud("run", "services", "get-iam-policy", COLLECTOR, CENTRAL)
    require(annotations.get("run.googleapis.com/invoker-iam-disabled") != "true"
            and not any({"allUsers", "allAuthenticatedUsers"}.intersection(b["members"])
                        for b in policy.get("bindings", [])), "Expected private collector IAM")
    require(any(b["role"] == "roles/run.invoker" and "serviceAccount:"+ACCOUNT in b["members"]
                for b in policy.get("bindings", [])), "Missing scheduler access to Central")
    retry("Checking East fallback", lambda: check_site(services[WEB, EAST]["status"]["url"]), 3)


def traffic(name, revision):
    cloud("run", "services", "update-traffic", name, CENTRAL,
          "--to-revisions="+revision+"=100", write=True)


def stage(name, suffix):
    revision = name+"-"+suffix
    print("Staging", revision)
    args = ["--image="+IMAGE, "--no-traffic", "--revision-suffix="+suffix]
    if name == WEB:
        args.extend(["--tag="+suffix, "--update-env-vars=WEATHER_PREPARED_ONLY=true"])
    cloud("run", "services", "update", name, CENTRAL, *args, write=True)
    live = cloud("run", "revisions", "describe", revision, CENTRAL)
    require(ready(live) and live["status"].get("imageDigest") == IMAGE, "Bad revision "+revision)
    if name == WEB:
        preview = next(t["url"] for t in service(name, REGION)["status"]["traffic"]
                       if t.get("tag") == suffix and t["revisionName"] == revision)
        retry("Checking preview", lambda: check_site(preview), 3)
    return revision


def create_mapping(region):
    if not mapping(region):
        cloud(*MAPPING, "create", "--region="+region, "--service="+WEB, "--domain="+DOMAIN, write=True)


def delete_mapping(region):
    cloud(*MAPPING, "delete", "--region="+region, "--domain="+DOMAIN, write=True)


def restore_domain():
    if not mapping(EAST):
        if mapping(REGION):
            delete_mapping(REGION)
        retry("Restoring East", lambda: create_mapping(EAST), 10)
    retry("Checking East mapping", lambda: check_mapping(EAST), 12)
    print("East domain restored")


def recover(label, action):
    try:
        action()
        return True
    except Exception as error:
        print(f"ROLLBACK NEEDS ATTENTION ({label}): {error}", file=sys.stderr)
        return False


def verify_running(central, revisions):
    jobs([central[COLLECTOR]])
    for name, revision in revisions.items():
        row = service(name, REGION)
        require(ready(row) and active(row) == revision, "Unexpected active revision of "+name)
    verify_posts(revisions[COLLECTOR])


def move():
    require(__debug__ and PROJECT == "weather-lab-rebuild-261208" and REGION == "us-central1",
            "Use the standard Python interpreter and Weather Lab project")
    os.environ["CLOUDSDK_BILLING_QUOTA_PROJECT"] = PROJECT
    services = {(n, r): service(n, r) for r in (EAST, REGION) for n in (WEB, COLLECTOR)}
    central = {n: services[n, REGION]["status"]["url"] for n in (WEB, COLLECTOR)}
    east = {n: services[n, EAST]["status"]["url"] for n in (WEB, COLLECTOR)}
    print("East fallback:", east[WEB], "Central:", central[WEB])
    if mapping(REGION):
        check_mapping(REGION)
        require(not mapping(EAST), "Unexpected second domain mapping")
        revisions = {n: active(services[n, REGION]) for n in central}
        verify_running(central, revisions)
        check_site(SITE)
        confirm_route(SITE, revisions[WEB])
        print("Already verified in Central. No changes.")
        return

    original = check_mapping(EAST)["metadata"]["uid"]
    require(original, "Cannot identify East domain mapping")
    before = jobs([east[COLLECTOR], central[COLLECTOR]])
    preflight(services)
    suffix = "central-"+secrets.token_hex(5)
    revisions = {n: stage(n, suffix) for n in (WEB, COLLECTOR)}
    switched, changed = [], []
    moving_domain = False
    try:
        for name in (WEB, COLLECTOR):
            switched.append(name)
            traffic(name, revisions[name])
        confirm_route(central[WEB], revisions[WEB])
        require(jobs([east[COLLECTOR], central[COLLECTOR]]) == before, "Schedules changed during staging")
        for name, url in before.items():
            if url != central[COLLECTOR]:
                changed.append(name)
                set_target(name, central[COLLECTOR])
        jobs([central[COLLECTOR]])
        for name in REQUIRED:
            # A job can already be running. Require a real successful request below.
            try:
                cloud(*SCHEDULER, "run", name, LOCATION, write=True)
            except subprocess.CalledProcessError:
                print("Waiting for scheduled run of", name)
        retry("Checking background updates", lambda: verify_posts(revisions[COLLECTOR]), 32, 10)
        retry("Checking Central data", lambda: check_site(central[WEB]), 3)
        verify_running(central, revisions)
        require(active(service(WEB, EAST)) == active(services[WEB, EAST]), "East web release changed")
        require(not mapping(REGION) and check_mapping(EAST)["metadata"]["uid"] == original,
                "Domain mapping changed during migration")
        print("Central checks passed. Moving", DOMAIN)
        moving_domain = True
        delete_mapping(EAST)
        retry("Claiming domain in Central", lambda: create_mapping(REGION), 10)
        retry("Checking mapping", lambda: check_mapping(REGION), 20)
        confirm_route(SITE, revisions[WEB])
        retry("Checking live site", lambda: check_site(SITE), 3)
        retry("Confirming live services", lambda: verify_running(central, revisions), 3, 10)
    except BaseException:
        print("Migration failed. Attempting rollback. East fallback:", east[WEB])
        if moving_domain and not recover("domain", restore_domain):
            print("Keeping verified Central services and jobs active until domain ownership is confirmed.")
            raise
        for name in reversed(changed):
            recover(name, lambda: retry("Restoring "+name, lambda: set_target(name, before[name]), 3))
        for name in reversed(switched):
            recover(name, lambda: traffic(name, active(services[name, REGION])))
        recover("original job targets", lambda: require(
            jobs([east[COLLECTOR], central[COLLECTOR]]) == before, "Check job targets"))
        if moving_domain:
            recover("East site", lambda: retry("Checking restored East", lambda: check_site(SITE), 3))
        raise
    print("VERIFIED:", SITE, "in", REGION, "with all five scheduled updates.")
    print("East services retained for recovery. No services, images or data were deleted.")


if __name__ == "__main__":
    move()
