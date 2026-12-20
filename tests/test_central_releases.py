from unittest.mock import Mock
import pytest
import release_central as release
import restore_six_tabs as old
import setup_releases as setup


def service_fakes(monkeypatch, module, active):
    writes = []
    def service(name, region):
        return {"status":{"url":"https://collector", "traffic":[
            {"percent":100,"revisionName":active[name]},
            {"revisionName":name+"-forecast-abcdef1234","tag":"forecast-abcdef1234",
             "url":"https://prior.run.app"}]}}
    def switch(name,revision):
        writes.append((name, revision))
        active[name] = revision
    monkeypatch.setattr(module,"service",service)
    monkeypatch.setattr(module,"traffic",switch)
    monkeypatch.setattr(module,"retry",lambda title, fn, *args:fn())
    return writes


@pytest.mark.parametrize("fail", ["preview", "live", None])
def test_restore_and_recover(monkeypatch, fail):
    state = {n:n+"-plots-f00dba11ee" for n in (old.COLLECTOR,old.WEB)}
    previous = state.copy()
    writes = service_fakes(monkeypatch,old,state)
    def cloud(*args,write=False):
        if write:
            assert args==("scheduler","jobs","run","weather-live-metar-clouds",old.LOCATION)
            return
        assert args[3] == old.ORIGINAL_COLLECTOR
        return {"status":{"conditions":[{"type":"Ready","status":"True"}],"imageDigest":old.IMAGE}}
    def check(url):
        if fail == ("live" if url==old.SITE else "preview"):
            raise RuntimeError(fail)
    monkeypatch.setattr(old,"read",lambda *a:"/static/app.js?v=forecast-clock-v2")
    monkeypatch.setattr(old,"verify_web",lambda url:None)
    monkeypatch.setattr(old,"check_hourly",check)
    monkeypatch.setattr(old,"cloud",cloud)
    monkeypatch.setattr(old,"jobs",lambda urls:None)
    if fail:
        with pytest.raises(RuntimeError, match=fail):
            old.restore()
        assert state==previous
        if fail=="preview":
            assert all(s==old.COLLECTOR for s,_ in writes)
    else:
        old.restore()
        old.restore()
        assert writes==[(old.COLLECTOR,old.ORIGINAL_COLLECTOR),(old.WEB,old.WEB+"-forecast-abcdef1234")]


def test_setup_rejects_broad_access_and_other_projects(monkeypatch):
    email="runtime@"+setup.PROJECT+".iam.gserviceaccount.com"
    monkeypatch.setattr(setup,"service",lambda *a:{"spec":{"template":{"spec":{"serviceAccountName":email}}}})
    monkeypatch.setattr(setup,"call",lambda *a:{"bindings":[{"role":"roles/editor","members":["serviceAccount:"+email]}]})
    with pytest.raises(RuntimeError,match="broad"):
        setup.configure()
    monkeypatch.setattr(setup,"call",lambda *a:{"projectNumber":"1234"})
    with pytest.raises(RuntimeError,match="project"):
        setup.main()


def test_trust_last_and_only_named_resources(monkeypatch):
    identities=["web@"+setup.PROJECT+".iam.gserviceaccount.com"]
    monkeypatch.setattr(setup,"runtimes",lambda:identities)
    grants=[]
    monkeypatch.setattr(setup,"bind",lambda *args:grants.append(args))
    provider={"attributeCondition":setup.CONDITION, "attributeMapping":{"google.subject":"assertion.repository_id"},
              "oidc":{"issuerUri":setup.ISSUER}}
    def call(*args,**kwargs):
        if "providers" in args:
            return [{"name":"p/providers/github"}] if "list" in args else provider
        if "roles" in args:
            return {"includedPermissions":list(setup.PERMS)}
        return {"displayName":setup.TITLE,"state":"ACTIVE"}
    monkeypatch.setattr(setup,"call",call)
    setup.configure()
    assert [a[0][3] for a in grants[:2]] == [old.WEB,old.COLLECTOR]
    assert grants[2][0][3]=="weather-lab-recovery"
    assert grants[3][0][-1]==identities[0]
    assert grants[4][1:]==("roles/iam.workloadIdentityUser",setup.SUBJECT)
    assert len(grants)==5 and "run.services.delete" not in setup.PERMS
    grants.clear()
    provider["attributeCondition"]="true"
    with pytest.raises(RuntimeError,match="trust"):
        setup.configure()
    assert not grants


@pytest.mark.parametrize("fail", ["preview","live","Unexpected image",None])
def test_future_release(monkeypatch, fail):
    state={n:n+"-old" for n in (release.COLLECTOR,release.WEB)}
    previous=state.copy()
    writes=service_fakes(monkeypatch,release,state)
    original=release.service
    tag="release-abcdef012345-1"
    monkeypatch.setenv("GITHUB_SHA","abcdef012345"+"0"*28)
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT","1")
    def service(n,r):
        result=original(n,r)
        result["status"]["latestReadyRevisionName"]=n+"-old"
        result["status"]["traffic"].append({"tag":tag,"revisionName":n+"-"+tag,"url":"preview"})
        return result
    monkeypatch.setattr(release,"service",service)
    def cloud(*args,write=False):
        if write:
            return
        assert args[:3] == ("run","revisions","describe")
        assert args[3] in [name+"-"+tag for name in state]
        return {"status":{"conditions":[{"type":"Ready","status":"True"}],
                          "imageDigest":"other" if fail=="Unexpected image" else release.IMAGE}}
    monkeypatch.setattr(release,"cloud",cloud)
    monkeypatch.setattr(release,"check_layout",Mock())
    def verify(url):
        if fail == ("live" if url==release.SITE else "preview"):
            raise RuntimeError(fail)
    monkeypatch.setattr(release,"verify",verify)
    with pytest.raises(RuntimeError):
        release.deploy("unknown:latest")
    assert not writes
    if fail:
        with pytest.raises(RuntimeError,match=fail):
            release.deploy(release.IMAGE)
        assert previous==state
    else:
        release.deploy(release.IMAGE)
        assert writes==[(n,n+"-"+tag) for n in (release.COLLECTOR,release.WEB)]
