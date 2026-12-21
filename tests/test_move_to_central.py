"""Exercise the Cloud Shell migration with fake Cloud Run, Scheduler and Logging."""
from io import BytesIO
import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest

import move_to_central as m


class Cloud:
    def __init__(self):
        self.owner = m.EAST
        self.routes = {(region, name): name+"-old" for region in (m.EAST, m.REGION)
                       for name in (m.COLLECTOR, m.WEB)}
        self.targets = dict.fromkeys(m.REQUIRED, self.url(m.EAST, m.COLLECTOR))
        self.events = []
        self.fail = None
        self.marker = None

    def url(self, region, name):
        return f"https://{name}.{region}.run.app"

    def check_site(self, url):
        self.events.append(("check", url))
        if self.fail == "assets" and "preview" in url:
            raise RuntimeError("bad CSS")

    def request(self, req, **kwargs):
        self.marker = req.get_header("User-agent")
        return BytesIO(b'{"history":[{"available":true}]}')

    def __call__(self, *args, write=False):
        def flag(name):
            return next((s.split("=", 1)[1] for s in args if s.startswith("--"+name+"=")), None)
        region = flag("region")
        if write:
            self.events.append(args)
        ready = {"conditions": [{"type": "Ready", "status": "True"}]}
        if args[:3] == ("storage", "buckets", "describe"):
            assert args[3] == "gs://shared"
            return {"location": m.REGION}
        if args[:3] == m.MAPPING:
            if args[3] == "list":
                return [{"metadata": {"name": m.DOMAIN, "uid": "uid-"+region},
                         "spec": {"routeName": m.WEB}, "status": ready}] if self.owner == region else []
            assert flag("domain") == m.DOMAIN
            if args[3] == "delete":
                assert self.owner == region
                self.owner = None
            else:
                assert args[3] == "create" and not self.owner and flag("service") == m.WEB
                if self.fail == "create" and region == m.REGION:
                    raise RuntimeError("cannot claim")
                self.owner = region
            return
        if args[:3] == ("run", "revisions", "describe"):
            return {"status": {**ready, "imageDigest": "changed" if self.fail == "digest" else m.IMAGE}}
        if args[:2] == ("run", "services"):
            name = args[3]
            if args[2] == "get-iam-policy":
                return {"bindings": [{"role": "roles/run.invoker", "members": ["serviceAccount:"+m.ACCOUNT]}]}
            if args[2] == "describe":
                bucket = "other" if region == m.REGION and self.fail == "bucket" else "shared"
                env = [{"name": "WEATHER_DATA_BUCKET", "value": bucket}]
                spec = {"containers": [{"env": env}]}
                traffic = [{"revisionName": self.routes[region, name], "percent": 100}]
                if region == m.REGION and name == m.WEB and hasattr(self, "tag"):
                    traffic.append({"tag": self.tag, "url": "https://preview.run.app",
                                    "revisionName": name+"-"+self.tag})
                return {"metadata": {"annotations": {"run.googleapis.com/ingress": "internal"}},
                        "spec": {"template": {"spec": spec}},
                        "status": {**ready, "traffic": traffic, "url": self.url(region, name)}}
            assert region == m.REGION and write
            if args[2] == "update":
                assert flag("image") == m.IMAGE and "--no-traffic" in args
                if name == m.WEB:
                    self.tag = flag("tag")
            else:
                assert args[2] == "update-traffic"
                self.routes[region, name] = flag("to-revisions").split("=")[0]
            return
        if args[:2] == m.SCHEDULER:
            assert flag("location") == m.REGION
            if args[2] == "list":
                return [{"name": m.PARENT+job, "state": "ENABLED", "httpTarget": {
                    "uri": base+"/collect/"+m.REQUIRED[job], "httpMethod": "POST",
                    "oidcToken": {"serviceAccountEmail": m.ACCOUNT, "audience": base}}}
                        for job, base in self.targets.items()]
            if args[2] == "update":
                name, base = args[4], flag("oidc-token-audience")
                assert flag("uri") == base+"/collect/"+m.REQUIRED[name]
                assert flag("oidc-service-account-email") == m.ACCOUNT
                self.targets[name] = base
                if self.fail == "partial" and "radar" in name and m.REGION in base:
                    raise RuntimeError("update timeout")
            else:
                assert args[2] == "run" and args[3] in m.REQUIRED
            return
        assert args[:2] == ("logging", "read") and m.REGION in args[2]
        if "userAgent" in args[2]:
            assert self.marker in args[2] and self.routes[m.REGION, m.WEB] in args[2]
            return [] if self.fail == "domain" and self.owner == m.REGION else [{}]
        assert self.routes[m.REGION, m.COLLECTOR] in args[2]
        self.events.append(("posts",))
        return [{"httpRequest": {"requestUrl": self.targets[name]+"/collect/"+path,
                                 "status": 502 if self.fail == "posts" and path == "satellite" else 200}}
                for name, path in m.REQUIRED.items()]


@pytest.fixture
def cloud(monkeypatch):
    fake = Cloud()
    monkeypatch.setattr(m, "cloud", fake)
    monkeypatch.setattr(m, "urlopen", fake.request)
    monkeypatch.setattr(m, "check_site", fake.check_site)
    monkeypatch.setattr(m.time, "sleep", lambda _: None)
    monkeypatch.setenv("CLOUDSDK_BILLING_QUOTA_PROJECT", "original")
    return fake


def test_cutover_and_rerun(cloud):
    m.move()
    assert cloud.owner == m.REGION
    assert set(cloud.targets.values()) == {cloud.url(m.REGION, m.COLLECTOR)}
    events = cloud.events
    switch = next(i for i, a in enumerate(events) if a[:4] == (*m.MAPPING, "delete"))
    assert ("posts",) in events[:switch]
    assert ("check", cloud.url(m.REGION, m.WEB)) in events[:switch]
    assert ("check", m.SITE) in events[switch:]
    assert len([a for a in events if a[:3] == (*m.SCHEDULER, "run")]) == len(m.REQUIRED)
    events.clear()
    m.move()
    assert all(a[0] in ("check", "posts") for a in events)


@pytest.mark.parametrize("failure", ["bucket", "digest", "assets", "partial", "posts", "create", "domain"])
def test_failure_restores_original_routing(cloud, failure):
    cloud.fail = failure
    targets, routes = cloud.targets.copy(), cloud.routes.copy()
    with pytest.raises(RuntimeError):
        m.move()
    assert (cloud.owner, cloud.targets, cloud.routes) == (m.EAST, targets, routes)
    if failure not in ("create", "domain"):
        assert not any(a[:3] == m.MAPPING for a in cloud.events)
    if failure in ("bucket", "digest"):
        assert not cloud.events


def test_assets_and_freshness(monkeypatch):
    root = Path(m.__file__).parent
    current = {"serverTime": "2026-12-12T18:03:00Z", "history": [{"hour": "2026-12-12T17:00:00Z"}]}
    monkeypatch.setattr(m, "read", lambda _, path: (root/"static/index.html").read_text()
                        if path == "/" else json.dumps(current))
    monkeypatch.setattr(m, "read_bytes", lambda _, path: (root/urlsplit(path).path.lstrip("/")).read_bytes())
    for name in ("check_layout", "check_hourly", "check_products"):
        monkeypatch.setattr(m, name, lambda *a, **kw: None)
    m.check_site(m.SITE)
    current["history"][0]["hour"] = "2026-12-12T16:00:00Z"
    with pytest.raises(RuntimeError, match="fallen behind"):
        m.check_site(m.SITE)
    monkeypatch.setattr(m, "read_bytes", lambda *_: b"<html>404</html>")
    with pytest.raises(RuntimeError, match="Unexpected asset"):
        m.check_site(m.SITE)
