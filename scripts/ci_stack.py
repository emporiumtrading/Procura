"""GitHub-hosted integration test. Local users, disposable bucket and synthetic portal only."""
import concurrent.futures
import socket
import ssl
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
import zipfile

import httpx
from cryptography.fernet import Fernet

if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
    raise SystemExit("Use the isolated CI stack")
work = Path(os.environ["RUNNER_TEMP"]) / "procura_ci"
tls = ssl.create_default_context(cafile=str(work / "issuer.crt"))
stack = json.loads((work / "stack.json").read_text())
local = "http://127.0.0.1:54321"
assert stack["API_URL"] == local
api = "http://127.0.0.1:8001"
anon = stack["ANON_KEY"]
service = stack["SERVICE_ROLE_KEY"]
os.environ.update(SUPABASE_URL=local, SUPABASE_SERVICE_ROLE_KEY=service, SUPABASE_ANON_KEY=anon,
                  ENVIRONMENT="staging", PROCURA_FREELLMAPI_SANDBOX="true", BIND_HOST="127.0.0.1", REDIS_URL="", CLAMD_HOST="127.0.0.1", CLAMD_PORT="13310", AUDIT_SIGNING_KEY=secrets.token_hex(32),
                  VAULT_ENCRYPTION_KEY=Fernet.generate_key().decode(),
                  PROCURA_ALLOWED_ORIGINS="https://localhost:8443", DEBUG="false")
from backend.job_monitor import UploadMonitor, probe_uploads
from backend.security.audit import verify_audit_log
from scripts.ci_recovery import recover, snapshot
from scripts.ci_staging import exercise_load
from scripts.ci_scanner import exercise_reload, version_fixture


def call(method, route, token=None, expected=(200, 201, 204), **options):
    assert route.startswith("/")
    hosted = route.startswith(("/rest/", "/auth/", "/storage/"))
    headers = options.pop("headers", {})
    if hosted:
        headers["apikey"] = service if token == service else anon
    if token:
        headers["Authorization"] = "Bearer " + token
    response = httpx.request(method, (local if hosted else api) + route, headers=headers,
                             timeout=20, follow_redirects=False, trust_env=False, **options)
    if response.status_code not in expected:
        # Avoid logging request bodies, session tokens or auth responses.
        detail = ""
        if route.startswith("/api/") and response.headers.get("content-type","").startswith("application/json"):
            detail = str(response.json().get("detail", ""))[:160]
        raise AssertionError((method, route.split("?")[0], response.status_code, detail))
    return response


def sql(statement):
    return subprocess.check_output(["docker","exec","-i","supabase_db_procura_ci","psql","-XAtq",
                                    "-v","ON_ERROR_STOP=1","-U","postgres","-d","postgres"],
                                   input=statement, text=True).strip()


def launch(version="backend"):
    assert version in ("backend", "previous-api") and stack["API_URL"] == local
    image = (work / (version + ".id")).read_text().strip()
    names = ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_ANON_KEY", "ENVIRONMENT",
             "BIND_HOST", "CLAMD_HOST", "CLAMD_PORT", "AUDIT_SIGNING_KEY", "PROCURA_ALLOWED_ORIGINS",
             "DEBUG", "REDIS_URL", "VAULT_ENCRYPTION_KEY", "PROCURA_FREELLMAPI_SANDBOX")
    # Only pass names to Docker. Never echo generated keys, access logs or container environments.
    args = ["docker", "run", "--detach", "--init", "--name", "procura-ci-api", "--network", "host",
            "--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--log-driver=none", "--health-interval=2s",
            "--health-start-period=30s"]
    for name in names:
        args.extend(["--env", name])
    args.append(image)
    if version == "previous-api":
        # The historical command predates BIND_HOST. Keep this fixture loopback-only too.
        args.extend(["uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8001",
                     "--workers", "2", "--no-access-log"])
    container = subprocess.check_output(args, text=True).strip()
    for _ in range(60):
        state = subprocess.check_output(["docker", "inspect", "--format",
            "{{.State.Running}} {{.State.Health.Status}}", container], text=True).strip()
        if not state.startswith("true "):
            raise RuntimeError("API container did not remain running")
        if state == "true healthy":
            uid = subprocess.check_output(["docker","exec",container,"id","-u"], text=True).strip()
            assert int(uid) > 0
            assert call("GET", "/health").json()["checks"]["database"] == "connected"
            print("PASS non-root API container healthy", version, image, flush=True)
            return container
        time.sleep(.5)
    raise RuntimeError("API container readiness deadline")


def stop_api(container):
    subprocess.run(["docker", "stop", "--time", "15", container], check=True, stdout=subprocess.DEVNULL)
    result = subprocess.check_output(["docker", "inspect", "--format",
        "{{.State.ExitCode}}", container], text=True).strip()
    subprocess.run(["docker", "rm", container], check=True, stdout=subprocess.DEVNULL)
    assert result in ("0", "143"), "API did not stop cleanly"


def stop(process):
    process.terminate()
    process.wait(timeout=15)


def bootstrap():
    users = {}
    for label in ["viewer", "officer", "admin"]:
        data = {"email": label+"@example.com", "password": secrets.token_urlsafe(24)+"Z7!"}
        created = call("POST","/auth/v1/admin/users",service,json={**data,"email_confirm":True}).json()
        session = call("POST","/auth/v1/token?grant_type=password",json=data).json()
        users[label] = {**data,"id":created["id"],"token":session["access_token"]}
    call("PATCH","/rest/v1/profiles?id=eq."+users["admin"]["id"],service,json={"role":"admin"})
    return users


@contextmanager
def scanner():
    proc = subprocess.Popen(["/usr/sbin/clamd", "--config-file="+str(work/"scanner.conf")])
    try:
        for _ in range(40):
            if proc.poll() is not None:
                raise RuntimeError("Scanner did not start")
            try:
                with socket.create_connection(("127.0.0.1",3310),timeout=1) as sock:
                    sock.sendall(b"zPING\0")
                    if sock.recv(32).startswith(b"PONG"):
                        break
            except OSError:
                pass
            time.sleep(.5)
        else:
            raise RuntimeError("No scanner readiness acknowledgment")
        yield
    finally:
        stop(proc)


def verify_origins(route):
    allowed = "https://localhost:8443"
    with httpx.Client(base_url=allowed, verify=tls, timeout=10, trust_env=False) as client:
        for origin in (allowed, "https://unapproved.invalid"):
            response = client.options(route, headers={
                "Origin":origin, "Access-Control-Request-Method":"POST",
                "Access-Control-Request-Headers":"authorization,content-type"})
            if origin == allowed:
                assert response.status_code == 200
                assert response.headers["access-control-allow-origin"] == allowed
            else:
                assert response.status_code == 400
                assert "access-control-allow-origin" not in response.headers
    print("PASS release proxy preflight permits configured test origin and declines unrelated origin",flush=True)


def library_check(sid, officer, viewer):
    first, = call("GET","/api/documents",officer).json()["data"]
    route = "/api/documents/"+first["id"]
    call("DELETE",route,viewer,expected=(403,))
    call("DELETE","/rest/v1/document_library?id=eq."+first["id"],officer,expected=(403,))
    updated = call("POST",route+"/new-version",officer,files={
        "file":("revised.txt",b"Second synthetic version","text/plain")}).json()
    assert updated["version"] == 2 and updated["parent_id"] == first["id"]
    call("POST",route+"/link/"+sid,officer,expected=(409,))
    route = "/api/documents/"+updated["id"]
    call("POST",route+"/link/"+sid,officer)
    assert call("DELETE",route,officer).json()["status"] == "archived"
    assert not call("GET","/api/documents",officer).json()["data"]
    call("POST",route+"/link/"+sid,officer,expected=(409,))
    call("POST",route+"/new-version",officer,files={
        "file":("late.txt",b"not stored","text/plain")},expected=(409,))
    assert sql("select count(*) from activity_logs where action='archive'") == "1"
    assert sql("select count(*) from storage.objects where bucket_id='document-library'") == "2"
    print("PASS version retirement blocks reuse and preserves linked document and archive event",flush=True)


def check_provider_settings(admin, officer, key):
    # Store generated values in the disposable database only. Never invoke a model endpoint.
    from backend.api_keys import get_api_key
    provider = key.split("_")[0].lower()
    path = "/api/settings/api-keys"
    item = path + "/" + key
    internal = "/api/admin/settings/api_key." + key
    direct = "/rest/v1/system_settings?key=eq.api_key." + key
    first, second = secrets.token_hex(24), secrets.token_hex(24)
    call("PUT", item, officer, json={"value":first}, expected=(403,))
    assert get_api_key(key) is None
    for value in (first, second):
        saved = call("PUT", item, admin, json={"value":value}).json()
        assert saved == {"success":True,"key":key,"preview":None}
        assert get_api_key(key) == value
        listed = call("GET", path, admin).json()["keys"][key]
        assert listed["configured"] and listed["source"] == "database" and listed["preview"] is None
        assert value not in json.dumps(listed)
        model = call("GET", "/api/admin/ai/config", admin).json()
        assert model["providers_available"][provider] and not model["model_approved"]
    assert not call("GET", direct, admin).json()
    assert not any(row["key"].startswith("api_key.") for row in call("GET","/api/admin/settings",admin).json()["settings"])
    call("GET",internal,admin,expected=(404,))
    call("PUT",internal,admin,json={"value":first},expected=(422,))
    call("PUT","/api/admin/settings/llm_provider",admin,json={"value":"unregistered"},expected=(422,))
    call("DELETE",internal,admin,expected=(422,))
    assert get_api_key(key) == second
    call("DELETE",item,admin)
    assert get_api_key(key) is None and not call("GET",direct,service).json()
    for _ in range(4):
        assert not call("GET",path,admin).json()["keys"][key]["configured"]
    print("PASS synthetic credential rotation across processes, private settings and removal without external traffic",flush=True)


def exercise(users):
    viewer, officer, admin = [users[name]["token"] for name in ("viewer","officer","admin")]
    uid = users["officer"]["id"]
    call("PATCH","/api/admin/users/"+uid,admin,json={"role":"contract_officer"})
    for who, role in [(viewer,"viewer"),(officer,"contract_officer"),(admin,"admin")]:
        assert call("GET","/api/admin/users/me",who).json()["data"]["role"] == role
    call("PATCH","/rest/v1/profiles?id=eq."+users["viewer"]["id"],viewer,
         json={"role":"admin"},expected=(403,))
    call("GET","/api/audit-logs",officer,expected=(403,))
    call("GET","/api/submissions",expected=(401,))
    call("GET","/api/submissions",viewer)
    print("PASS local Auth sign-in, audited role assignment, self-service denial and route roles",flush=True)

    for route in ("discovery/config", "workflows/config", "feature-flags"):
        call("GET", "/api/admin/" + route, viewer, expected=(403,))
    discovery = "/api/admin/discovery/config"
    change = {"settings": {"naics_filter": ["541512"], "auto_enabled": False}}
    call("PUT", discovery, officer, json=change, expected=(403,))
    assert call("PUT", discovery, admin, json=change).json()["updated"]
    config = call("GET", discovery, admin).json()
    assert isinstance(config["sources"], list) and config["naics_filters"] == ["541512"]
    assert config["settings"]["auto_enabled"] is False
    flow = "/api/admin/workflows/config"
    call("PUT", flow, admin, json={"autonomy_enabled":True}, expected=(409,))
    assert call("GET", flow, admin).json()["autonomy"]["enabled"] is False
    flags = call("GET", "/api/admin/feature-flags", admin).json()["flags"]
    assert any(flag["key"] == "browser_automation" and not flag["enabled"] for flag in flags)
    print("PASS staging admin discovery readback, manual workflow and role restrictions", flush=True)
    check_provider_settings(admin, officer, "GOOGLE_API_KEY")
    check_provider_settings(admin, officer, "FREELLMAPI_API_KEY")
    assert not call("POST", "/api/settings/api-keys/FREELLMAPI_API_KEY/test", admin).json()["success"]
    call("PUT", "/api/settings/general", admin, json={"llm_provider":"freellmapi", "llm_model":"auto"}, expected=(422,))
    print("PASS FreeLLMAPI vault rotation, role checks, disabled access and rejected auto routing")
    notice = {"title":"Synthetic request","external_ref":"SYN-001","agency":"Fixture","source":"sam.gov",
              "posted_date":"2026-12-01","due_date":"2030-02-01"}
    oid = call("POST","/rest/v1/opportunities",service,headers={"Prefer":"return=representation"},
               json=notice).json()[0]["id"]
    create = {"opportunity_id":oid,"portal":"fixture","due_date":notice["due_date"]}
    call("POST","/api/submissions",viewer,json=create,expected=(403,))
    def draft(_):
        return call("POST","/api/submissions",officer,json=create).json()["id"]
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        sid, retry = pool.map(draft, range(2))
    assert sid == retry
    drafts = Path("supabase/draft_inventory.sql").read_text()
    for days, due in [(0, "f"), (6, "f"), (8, "t")]:
        query = drafts.replace("review_at <= now()", f"review_at <= now() + interval '{days} days'")
        draft_id, _, flag, action = sql("begin read only;\n" + query + "\ncommit;").split("|")
        assert (draft_id, flag, action) == (sid, due, "review-only")
    print("PASS seven-day review covers a synthetic draft without attachments", flush=True)
    path = "/api/submissions/"+sid
    def current():
        return call("GET",path,officer).json()
    assert len(current()["tasks"]) == 5
    assert call("GET","/api/submissions",officer).json()["total"] == 1
    # No daemon is running yet. A clean-looking upload must leave no metadata or object.
    call("POST",path+"/files",officer,files={"file":("offline.txt",b"offline","text/plain")},
         expected=(503,))
    assert not current()["files"]
    assert sql("select count(*) from storage.objects where bucket_id='submission-files'") == "0"
    print("PASS absent scanner blocks upload before metadata and object writes",flush=True)
    assert call("GET","/health").json()["checks"]["uploads"] == "unavailable"
    monitor = UploadMonitor()

    def check_alert(state, event):
        report = monitor.update(probe_uploads("127.0.0.1:8001"), time.monotonic())
        assert report == {"component": "procura-uploads", "event": event, "state": state}

    check_alert("unavailable", "blocked")
    with scanner(), version_fixture() as feed:
        check_alert("stale", "blocked")
        health = call("GET","/health").json()
        assert health["status"] == "degraded" and health["checks"]["uploads"] == "stale"
        call("POST",path+"/files",officer,files={"file":("old.txt",b"stale","text/plain")},
             expected=(503,))
        assert feed.scans == 0 and not current()["files"]
        assert sql("select count(*) from storage.objects where bucket_id='submission-files'") == "0"
        feed.age = 1
        check_alert("current", "recovered")
        print("PASS upload monitor reported absent and stale definitions then recovery", flush=True)
        assert call("GET","/health").json()["checks"]["uploads"] == "current"
        print("PASS stale fixture definitions stop uploads before streaming, refreshed metadata restores service")
        call("POST",path+"/files",officer,files={"file":("reject.txt",b"Procura inert scanner control","text/plain")},
             expected=(422,))
        assert not current()["files"]
        refreshed = exercise_reload(work)
        call("POST",path+"/files",officer,files={"file":("new.txt",refreshed,"text/plain")},expected=(422,))
        assert not current()["files"]
        assert sql("select count(*) from storage.objects where bucket_id='submission-files'") == "0"
        print("PASS clamd loaded a new local definition and API rejected the marker without storage writes")
        sample = b"Synthetic proposal exhibit"
        wait_route(True)
        verify_origins(path+"/files")
        exercise_load(work, tls, users, sid)
        assert not current()["files"] and not current()["handoffs"]
        browser_check(users["officer"], sid)
        # The browser verified a global sign-out. Get an independent session for
        # the remainder of the local fixture rather than relying on a revoked one.
        account = users["officer"]
        credentials = {k: account[k] for k in ("email", "password")}
        officer = account["token"] = call("POST", "/auth/v1/token?grant_type=password",
                                          json=credentials).json()["access_token"]
        browser_check(account, library_upload=True)
        browser_check(users["viewer"], library_only=True)
        library_check(sid, officer, viewer)
        assert feed.scans >= 4
    record, = call("GET","/rest/v1/submission_files?submission_id=eq."+sid,service).json()
    route = path+"/files/"+record["id"]
    call("GET",route,viewer,expected=(403,))
    assert call("GET",route,officer).content == sample
    assert call("GET",route,admin).headers["cache-control"] == "no-store"
    assert record["scan_status"] == "clean"
    assert record["content_sha256"] == hashlib.sha256(sample).hexdigest()
    obj = "/storage/v1/object/"+record["storage_path"]
    call("GET",obj,viewer,expected=(400,401,403,404))
    call("PUT",obj,viewer,content=b"denied",expected=(400,401,403,404))
    call("DELETE",obj,viewer,expected=(200,400,401,403,404))
    assert call("GET",obj,service).content == sample
    print("PASS concurrent draft retries, real clamd test definition, private Storage and metadata",flush=True)
    import asyncio
    from scripts.ci_model import rehearse
    from backend.model_registry import DEFAULTS
    config = {"llm_provider":"google","llm_model":DEFAULTS["google"],
              "llm_temperature":0.2,"llm_max_tokens":2048}
    call("PUT","/api/settings/general",officer,json=config,expected=(403,))
    assert call("PUT","/api/settings/general",admin,json=config).json()["updated"] == config
    call("PUT","/api/settings/general",admin,json=dict(config,llm_model="invalid-model"),expected=(422,))
    effective = call("GET","/api/settings/general",admin).json()
    assert all(effective[k] == v for k,v in config.items())
    browser_check(users["admin"], model=config["llm_model"])
    asyncio.run(rehearse(oid, sid, users["officer"]))
    version = current()["package_version"]
    call("POST",path+f"/approve?step=legal&version={version}",officer)
    sections = current()["proposal_sections"]
    sections["cover_letter"]["content"] = "Synthetic revision"
    call("PATCH",path+f"/sections?version={version}",officer,json=sections)
    call("POST",path+f"/approve?step=finance&version={version}",officer,expected=(409,))
    version = current()["package_version"]
    for step in ["legal","finance"]:
        call("POST",path+f"/approve?step={step}&version={version}",officer)
    assert call("POST",path+"/finalize?dry_run=true",officer).json()["status"] == "simulated"
    assert not current()["handoffs"]
    def prepare(_):
        return call("POST",path+"/finalize",officer).json()["run_id"]
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        run, retry = pool.map(prepare, range(2))
    assert run == retry and len(current()["handoffs"]) == 1
    call("POST",path+"/files",officer,files={"file":("late.txt",sample,"text/plain")},expected=(409,))
    assert sql("select count(*) from storage.objects where bucket_id='submission-files'") == "1"
    package = call("GET",path+"/package",officer).content
    handoff = current()["handoffs"][0]
    assert hashlib.sha256(package).hexdigest() == handoff["package_sha256"]
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        members = {name.split("-",1)[1]:archive.read(name) for name in archive.namelist()
                   if name.startswith("files/")}
        assert members == {"sample.txt":sample, "revised.txt":b"Second synthetic version"}
        assert json.loads(archive.read("proposal.json")) == sections and len(sections) == 5
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["reference"] == notice["external_ref"] and manifest["portal"] == "fixture"
    print("PASS revised package, stale review rejection, simulation and one prepared handoff",flush=True)
    return path, package, handoff, obj, sample


def browser_check(account, sid=None, model=None, library_only=False, package_sha=None, library_upload=False, receipt=None):
    subprocess.run(["node","scripts/ci_browser.mjs"],input=json.dumps({
        "receipt":receipt, "libraryOnly":library_only, "packageSha":package_sha, "libraryUpload":library_upload,
        "email":account["email"],"password":account["password"],"sid":sid,"model":model}),text=True,check=True)


def wait_route(ready):
    # An unauthenticated request reaches FastAPI only while the server is in rotation.
    with httpx.Client(base_url="https://localhost:8443", trust_env=False, verify=tls, timeout=10) as client:
        for _ in range(40):
            try:
                response = client.get("/api/submissions")
                if ready and response.status_code == 401:
                    health = client.get("/api/health")
                    assert health.status_code == 200 and health.json()["checks"]["database"] == "connected"
                    return
                if not ready and response.status_code == 503 and response.json() == {"status":"unavailable"}:
                    for _ in range(3):
                        assert client.get("/api/submissions").status_code == 503
                    return
            except httpx.HTTPError:
                pass
            time.sleep(.5)
    raise RuntimeError("Router did not reach expected readiness")


def check_restore(obj, sample, event):
    # Only these four synthetic tables and one object leave the primary test namespace.
    # Restore COPY data to separate empty tables inside this disposable CI database.
    import re
    tables = ["submissions","filing_handoffs","audit_logs","submission_files"]
    backup = subprocess.check_output(["docker","exec","supabase_db_procura_ci","pg_dump",
        "-U","postgres","-d","postgres","--data-only","--no-owner","--no-privileges",
        *["--table=public."+t for t in tables]], text=True)
    saved = call("GET",obj,service).content
    assert saved == sample
    started = time.monotonic()
    sql("create schema ci_restore;"+"".join(
        f"create table ci_restore.{t} as select * from public.{t} with no data;" for t in tables))
    copies = re.findall(r"^COPY public\.(\w+) (\([^\n]+ FROM stdin;\n.*?^\\\.$)",backup,re.M|re.S)
    assert sorted(name for name,_ in copies)==sorted(tables)
    sql("begin;\n"+"".join(f"COPY ci_restore.{name} {body}\n" for name,body in copies)+"commit;\n")
    for t in tables:
        assert sql(f"select count(*) from ci_restore.{t}")=="1"
    data=json.loads(sql("select row_to_json(a) from ci_restore.audit_logs a"))
    assert data["id"] == event["id"] and verify_audit_log(data,data["confirmation_hash"])
    digest=sql("select content_sha256 from ci_restore.submission_files")
    recovered="/storage/v1/object/submission-files/ci-restore/"+secrets.token_hex(16)
    call("POST",recovered,service,content=saved,headers={"Content-Type":"text/plain"})
    assert hashlib.sha256(call("GET",recovered,service).content).hexdigest()==digest
    assert sql("select state from ci_restore.filing_handoffs")=="confirmed"
    assert sql("select status from ci_restore.submissions")=="submitted"
    elapsed = round((time.monotonic()-started)*1000)
    inventory = Path("supabase/storage_inventory.sql").read_text()
    assert sql(Path("supabase/draft_inventory.sql").read_text()) == ""
    report = sql("begin read only;\n" + inventory + "\ncommit;")
    rows = [line.split("|") for line in report.splitlines()]
    assert [(row[0],row[3]) for row in rows] == [("linked","f")] * 3 + [("unreferenced","f")]
    assert rows[-1][1] == recovered.removeprefix("/storage/v1/object/")
    expected = {"archived":"preserve-filing", "attachment":"preserve-filing",
                "superseded":"review-only", "unreferenced":"reconcile-first"}
    assert {r[4]:r[5] for r in rows} == expected
    # Advance only the comparison timestamp in the read-only inventory.
    for days, due in [(2, {"unreferenced"}), (8, set(expected))]:
        later = sql(inventory.replace("review_at <= now()", f"review_at <= now() + interval '{days} days'"))
        projected = [line.split("|") for line in later.splitlines()]
        assert {r[4] for r in projected if r[3] == "t"} == due
        assert {r[4]:r[5] for r in projected} == expected
    assert hashlib.sha256(call("GET", recovered, service).content).hexdigest() == digest
    print("PASS unlinked restore copy retained for reconciliation after projected reviews")
    print("PASS 24-hour and seven-day reviews preserve filed and archived evidence without deletion")
    print("PASS synthetic table and object restore, verified signature and bytes, elapsed ms",
          elapsed,flush=True)
    return recovered


def outage(path, admin, event, portal, file_path, sample):
    started = time.monotonic()
    container="supabase_rest_procura_ci"
    subprocess.run(["docker","stop","-t","4",container],check=True,stdout=subprocess.DEVNULL)
    try:
        call("GET","/health",expected=(503,))
        detected = time.monotonic()
        call("GET","/live")
        wait_route(False)
        withdrawn = time.monotonic()
        call("GET","/api/submissions",expected=(401,))
        print("PASS router withdrew traffic while API still accepted direct requests",flush=True)
    finally:
        subprocess.run(["docker","start",container],check=True,stdout=subprocess.DEVNULL)
    for _ in range(30):
        if httpx.get(api+"/health",trust_env=False).status_code==200:
            wait_route(True)
            readmitted = time.monotonic()
            break
        time.sleep(1)
    else:
        raise RuntimeError("Readiness failed to recover")

    record = call("GET", path, admin).json()
    confirmed, = record["handoffs"]
    evidence, = portal.entries
    assert record["status"] == "submitted" and confirmed["state"] == "confirmed"
    assert confirmed["receipt"] == evidence["reference"]
    assert confirmed["package_sha256"] == evidence["package_sha256"]
    signed, = call("GET", "/api/audit-logs/export/json", admin).json()["logs"]
    assert signed["id"] == event["id"] and signed["confirmation_hash"] == event["confirmation_hash"]
    assert verify_audit_log(signed, event["confirmation_hash"])
    assert call("GET", file_path, admin).content == sample
    verified = time.monotonic()
    report = {
        "revision": os.environ["PROCURA_REVISION"], "synthetic": True,
        "operator_acknowledged": False, "signed_receipts": 1, "attachment_verified": True,
        "trigger_to_detection_ms": round((detected - started) * 1000),
        "detection_to_withdrawal_ms": round((withdrawn - detected) * 1000),
        "detection_to_readmission_ms": round((readmitted - detected) * 1000),
        "detection_to_verified_ms": round((verified - detected) * 1000),
    }
    (work / "evidence" / "incident.json").write_text(json.dumps(report, indent=2) + "\n")
    print("PASS PostgREST stop, readiness withdrawal, liveness and recovery", flush=True)
    print("PASS synthetic incident", json.dumps(report), flush=True)


class SyntheticPortal:
    """An independent receipt ledger. The fixture loses its reply after accepting one package."""
    def __init__(self):
        self.entries = []

    def accept(self, archive):
        with zipfile.ZipFile(io.BytesIO(archive)) as data:
            manifest = json.loads(data.read("manifest.json"))
            assert manifest["reference"] == "SYN-001"
            assert manifest["portal"] == "fixture"
            for item in manifest["files"]:
                body = data.read(item["path"])
                assert item["size"] == len(body) and item["sha256"] == hashlib.sha256(body).hexdigest()
        self.entries.append({"reference": "SYN-"+secrets.token_hex(10),
                             "package_sha256":hashlib.sha256(archive).hexdigest(),
                             "notice":manifest["reference"],"portal":manifest["portal"]})
        raise TimeoutError("Synthetic acknowledgment loss")


def main():
    assert sql("""select count(*) from pg_proc p join pg_namespace n on p.pronamespace=n.oid
                  where n.nspname='public' and p.proname in ('add_library_version','prepare_filing','confirm_filing')
                  and (has_function_privilege('anon',p.oid,'EXECUTE') or
                       has_function_privilege('authenticated',p.oid,'EXECUTE'))""") == "0"
    users = bootstrap()
    process = launch()
    try:
        path, package, handoff, obj, sample = exercise(users)
        portal = SyntheticPortal()
        try:
            portal.accept(package)
        except TimeoutError:
            pending = call("GET",path,users["officer"]["token"]).json()
            assert pending["status"] != "submitted"
            assert [h["state"] for h in pending["handoffs"]] == ["prepared"]
        else:
            raise AssertionError("Expected a lost reply")
    finally:
        stop_api(process)
    officer, admin = users["officer"]["token"], users["admin"]["token"]
    process = launch()
    try:
        assert call("GET",path+"/package",officer).content == package
        wait_route(True)
        browser_check(users["officer"], sid=handoff["submission_id"], package_sha=handoff["package_sha256"])
        # Observe the existing portal record, never repeat a portal action.
        evidence, = portal.entries
        assert handoff["package_sha256"] == evidence["package_sha256"]
        receipt = {"reference":evidence["reference"],"handoff_id":handoff["id"],
                   "package_sha256":handoff["package_sha256"]}
        call("POST",path+"/receipt",officer,json=receipt)
        call("POST",path+"/receipt?verify=true",officer,json=receipt,expected=(403,))
        call("POST",path+"/receipt?verify=true",admin,json={**receipt,"reference":"WRONG"},expected=(409,))
        record = call("GET",path,admin).json()
        assert record["portal"] == evidence["portal"] and record["opportunity"]["external_ref"] == evidence["notice"]
        assert record["handoffs"][0]["receipt"] == evidence["reference"]
        assert record["handoffs"][0]["package_sha256"] == evidence["package_sha256"]
        pending_backup = snapshot(sql, lambda key: call("GET","/storage/v1/object/"+key,service).content)
        call("POST",path+"/receipt?verify=true",admin,json=receipt)
        assert len(portal.entries) == 1
        print("PASS lost acknowledgment, one fixture portal entry and independent ledger reconciliation")
        call("POST",path+"/receipt?verify=true",admin,json=receipt,expected=(409,))
        logs = call("GET","/api/audit-logs/export/json",admin).json()["logs"]
        assert len(logs) == 1
        event = logs[0]
        assert verify_audit_log(event,event["confirmation_hash"])
        assert not verify_audit_log(dict(event,receipt_id="changed"),event["confirmation_hash"])
        assert call("GET","/api/audit-logs/"+event["id"]+"/verify",admin).json()["success"]
        assert call("GET",path,officer).json()["status"] == "submitted"
        print("PASS API restart, independent receipt and signed JSON export with alteration rejection")
        call("POST","/auth/v1/logout",officer)
        print("PASS local sign-out",flush=True)
        recover(sql, pending_backup, users, event, portal.entries)
        recovered = check_restore(obj,sample,event)
        # This generated local fixture has a separate, already verified recovery copy.
        assert stack["API_URL"] == local and sample == b"Synthetic proposal exhibit"
        file_path = path+"/files/"+record["files"][0]["id"]
        call("PUT",obj,service,content=b"X"*len(sample),headers={"Content-Type":"text/plain"})
        call("GET",file_path,admin,expected=(409,))
        restored_bytes = call("GET",recovered,service).content
        assert restored_bytes == sample
        call("PUT",obj,service,content=restored_bytes,headers={"Content-Type":"text/plain"})
        assert call("GET",file_path,admin).content == sample
        print("PASS changed object refused and verified recovery bytes readable through API",flush=True)
        wait_route(True)
        browser_check(users["admin"], receipt=evidence["reference"])
        browser_check(users["viewer"])
        old = {k: users["viewer"][k] for k in ("email", "password")}
        rejected = call("POST", "/auth/v1/token?grant_type=password", json=old, expected=(400,))
        assert rejected.json().get("error_code") == "invalid_credentials"
        print("PASS private mail recovery rejected the superseded synthetic password", flush=True)
        outage(path, admin, event, portal, file_path, sample)
    finally:
        stop_api(process)


    # No queue, portal connector or schema reversal. Exercise the previous API against
    # the same committed state and prove readmission without re-issuing a write.
    before = time.monotonic()
    for version in ("previous-api", "backend"):
        process = launch(version)
        try:
            wait_route(True)
            restored = call("GET",path,admin).json()
            assert restored["status"] == "submitted"
            if version == "backend":
                assert call("GET",file_path,admin).content == sample
                print("PASS candidate restart retrieves exact restored attachment",flush=True)
            confirmed, = restored["handoffs"]
            assert confirmed["state"] == "confirmed" and confirmed["id"] == handoff["id"]
            assert confirmed["receipt"] == evidence["reference"]
            assert call("GET","/api/audit-logs/"+event["id"]+"/verify",admin).json()["success"]
            assert sql("select count(*) from audit_logs") == "1" and len(portal.entries) == 1
        finally:
            stop_api(process)
    print("PASS API rollback and roll-forward, one signed receipt preserved, elapsed ms",
          round((time.monotonic()-before)*1000),flush=True)


if __name__ == "__main__":
    try:
        httpx.get("https://127.0.0.1:8443/", verify=tls, timeout=5, trust_env=False)
    except httpx.ConnectError as exc:
        if "CERTIFICATE_VERIFY_FAILED" not in str(exc):
            raise
    else:
        raise AssertionError("Wrong certificate hostname accepted")
    print("PASS frontend container with test issuer and incorrect hostname rejection",flush=True)
    main()
