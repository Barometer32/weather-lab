"""One-time setup from an authenticated Weather Lab Cloud Shell. No saved keys."""
import json
import subprocess
import sys
from move_to_central import WEB, COLLECTOR, PROJECT, REGION, CENTRAL, require, retry, service
from restore_six_tabs import restore

NUMBER = "647495580676"
POOL = "weather-lab-releases"
PROVIDER = "github"
ACCOUNT = "weather-release"
EMAIL = f"{ACCOUNT}@{PROJECT}.iam.gserviceaccount.com"
MEMBER = "serviceAccount:"+EMAIL
ROLE = "weatherLabPublisher"
TITLE = "Weather Lab release automation"
REPO_ID = "1411906373"
REF = "refs/heads/experimental-airport-plots"
WORKFLOW = "Barometer32/weather-lab/.github/workflows/weather-release.yml@"+REF
ISSUER = "https://token.actions.githubusercontent.com"
CONDITION = " && ".join([
    f"assertion.repository_id=='{REPO_ID}'", "assertion.repository_owner_id=='281261045'",
    f"assertion.ref=='{REF}'", "assertion.event_name=='push'",
    f"assertion.workflow_ref=='{WORKFLOW}'", "assertion.runner_environment=='github-hosted'"])
SUBJECT = f"principal://iam.googleapis.com/projects/{NUMBER}/locations/global/workloadIdentityPools/{POOL}/subject/{REPO_ID}"
WIP = ("iam", "workload-identity-pools")
GLOBAL = "--location=global"
AT_POOL = "--workload-identity-pool="+POOL
SA = ("iam", "service-accounts")
PERMS = {"run.services.get", "run.services.update", "run.revisions.get", "run.revisions.list"}


def call(*args, optional=False):
    cmd = ["gcloud", *args, "--quiet", "--project="+PROJECT, "--format=json"]
    p = subprocess.run(cmd, text=True, capture_output=True)
    if p.returncode:
        if optional and ("NOT_FOUND" in p.stderr or "not found" in p.stderr.lower()):
            return None
        raise RuntimeError(" ".join(cmd[:5])+" failed. "+p.stderr.strip())
    return json.loads(p.stdout) if p.stdout.strip() else {}


def bind(args, role, member=MEMBER):
    retry("Granting "+role, lambda: call(*args, "--role="+role, "--member="+member, "--condition=None"), 4)


def runtimes():
    identities = set()
    for name in (WEB, COLLECTOR):
        email = service(name, REGION)["spec"]["template"]["spec"].get("serviceAccountName")
        require(email and (email.endswith("@"+PROJECT+".iam.gserviceaccount.com")
                           or email == NUMBER+"-compute@developer.gserviceaccount.com") and email != EMAIL,
                "Expected a dedicated Weather Lab runtime account for "+name+". No release access granted.")
        identities.add(email)
    policy = call("projects", "get-iam-policy", PROJECT)
    for binding in policy.get("bindings", []):
        members = set(binding["members"])
        require(MEMBER not in members, "Release account already has a project role. Review before continuing.")
        if any("serviceAccount:"+account in members for account in identities):
            require(binding["role"] not in ("roles/editor", "roles/owner") and
                    "admin" not in binding["role"].lower(), "Review broad runtime permissions first.")
    return sorted(identities)


def configure():
    accounts = runtimes()
    print("Deployment scope:", WEB, COLLECTOR, "in", REGION, "with runtime identities", *accounts)
    call("services", "enable", "sts.googleapis.com", "iamcredentials.googleapis.com", "iam.googleapis.com")
    if not call(*WIP, "describe", POOL, GLOBAL, optional=True):
        call(*WIP, "create", POOL, GLOBAL, "--display-name="+TITLE)
    pool = call(*WIP, "describe", POOL, GLOBAL)
    require(pool.get("displayName") == TITLE and pool.get("state") == "ACTIVE" and not pool.get("disabled"),
            "Check the release identity pool before continuing.")
    providers = call(*WIP, "providers", "list", GLOBAL, AT_POOL)
    require(all(p["name"].endswith("/providers/"+PROVIDER) for p in providers),
            "Unexpected provider in release pool.")
    if not providers:
        call(*WIP, "providers", "create-oidc", PROVIDER, GLOBAL, AT_POOL, "--issuer-uri="+ISSUER,
             "--attribute-mapping=google.subject=assertion.repository_id", "--attribute-condition="+CONDITION)
    provider = call(*WIP, "providers", "describe", PROVIDER, GLOBAL, AT_POOL)
    require(provider.get("attributeCondition") == CONDITION and not provider.get("disabled")
            and provider.get("attributeMapping") == {"google.subject":"assertion.repository_id"}
            and provider["oidc"]["issuerUri"] == ISSUER and not provider["oidc"].get("allowedAudiences"),
            "Unexpected trust configuration. No bindings added.")
    if not call(*SA, "describe", EMAIL, optional=True):
        call(*SA, "create", ACCOUNT, "--display-name="+TITLE)
    def account_check():
        account = call(*SA, "describe", EMAIL)
        require(account.get("displayName") == TITLE and not account.get("disabled"), "Check release account.")
    retry("Waiting for release account", account_check)
    policy = call(*SA, "get-iam-policy", EMAIL)
    require(all(b["role"] == "roles/iam.workloadIdentityUser" and b["members"] == [SUBJECT]
                for b in policy.get("bindings", [])), "Review existing account bindings first.")
    if not call("iam", "roles", "describe", ROLE, optional=True):
        call("iam", "roles", "create", ROLE, "--title="+TITLE, "--stage=GA",
             "--permissions="+",".join(sorted(PERMS)))
    role = call("iam", "roles", "describe", ROLE)
    require(set(role["includedPermissions"]) == PERMS and not role.get("deleted"), "Check custom role.")
    for name in (WEB, COLLECTOR):
        bind(("run","services","add-iam-policy-binding",name,CENTRAL), f"projects/{PROJECT}/roles/{ROLE}")
    bind(("artifacts","repositories","add-iam-policy-binding","weather-lab-recovery","--location=us"),
         "roles/artifactregistry.writer")
    for email in accounts:
        bind((*SA, "add-iam-policy-binding", email), "roles/iam.serviceAccountUser")
    # Enable federation last. No service-account key is created or downloaded.
    bind((*SA, "add-iam-policy-binding", EMAIL), "roles/iam.workloadIdentityUser", SUBJECT)
    print("CONFIGURED: GitHub release access for Weather Lab. Verify with the next GitHub release.")


def main():
    require(__debug__ and PROJECT == "weather-lab-rebuild-261208" and REGION == "us-central1"
            and str(call("projects","describe",PROJECT)["projectNumber"]) == NUMBER, "Unexpected project")
    if sys.argv[1:] == ["--disable"]:
        call(*SA, "disable", EMAIL)
        print("Weather Lab release account disabled.")
        return
    require(not sys.argv[1:] or sys.argv[1:] == ["--setup-only"], "Unexpected options")
    if not sys.argv[1:]:
        restore()
        print("VERIFIED: Original six tabs live at https://weather-lab.cloud.run")
    configure()


if __name__ == "__main__":
    main()
