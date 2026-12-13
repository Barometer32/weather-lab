import json
from pathlib import Path
import tarfile

import pytest

import deploy_forecast_clock as d


@pytest.mark.parametrize("failure", ["preview", "public", None])
def test_web_only_release(monkeypatch, failure):
    original = "weather-lab-central"
    candidate = "weather-lab-forecast-test"
    new_image = d.IMAGE.split("@")[0]+"@sha256:"+"a"*64
    switched = []
    checks = []

    def service(name, region):
        assert name == d.WEB and region == "us-central1"
        return {"status": {"traffic": [
            {"percent": 100, "revisionName": switched[-1] if switched else original},
            {"revisionName": candidate, "tag": "forecast-test", "url": "preview"}]}}

    def cloud(*args, write=False):
        if write:
            assert args[:4] == ("run", "services", "update", "weather-lab")
            assert "--no-traffic" in args and "--region=us-central1" in args
            return
        assert args[:3] == ("run", "revisions", "describe")
        return {"status": {"imageDigest": d.IMAGE if args[3] == original else new_image,
                           "conditions": [{"type": "Ready", "status": "True"}]}}

    def verify(base):
        checks.append(base)
        if base == ("preview" if failure == "preview" else d.SITE if failure == "public" else ""):
            raise RuntimeError("failed check")

    monkeypatch.setattr(d, "service", service)
    monkeypatch.setattr(d, "cloud", cloud)
    monkeypatch.setattr(d, "build", lambda *_: new_image)
    monkeypatch.setattr(d, "verify", verify)
    monkeypatch.setattr(d, "traffic", lambda name, revision: switched.append(revision))
    monkeypatch.setattr(d, "retry", lambda label, check, *args: check())
    monkeypatch.setattr(d.secrets, "token_hex", lambda _: "test")
    monkeypatch.chdir(Path(d.__file__).parent)
    if failure:
        with pytest.raises(RuntimeError, match="failed check"):
            d.main()
        assert switched == ([] if failure == "preview" else [candidate, original])
    else:
        d.main()
        assert switched == [candidate]
        assert checks == ["preview", d.SITE]


def test_overlay_targets_only_static_files(monkeypatch, tmp_path):
    def append(args, env, check):
        assert args[:4] == ["crane", "append", "-b", d.IMAGE]
        with tarfile.open(args[5]) as layer:
            assert layer.getnames() == ["app/static/"+n for n in ("index.html", *d.ASSETS)]
        assert json.loads((Path(env["DOCKER_CONFIG"])/"config.json").read_text())["credHelpers"]
    monkeypatch.setattr(d.shutil, "which", lambda _: "crane")
    monkeypatch.setattr(d.subprocess, "run", append)
    monkeypatch.setattr(d.subprocess, "check_output", lambda *a, **kw: "sha256:"+"a"*64)
    assert d.build("test", tmp_path).endswith("@sha256:"+"a"*64)
