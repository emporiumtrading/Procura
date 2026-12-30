"""Network-free manual filing exercise using the application package and audit code."""
import io
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.automation.submission_engine import build_package, receipt_event, sha

sys.modules["backend.config"] = SimpleNamespace(settings=SimpleNamespace(AUDIT_SIGNING_KEY="test-only"))
audit = SimpleNamespace(**runpy.run_path("backend/security/audit.py"))
args = json.load(sys.stdin)
if "saved" in args:
    row = args["saved"]
    assert audit.verify_audit_log(row, row["confirmation_hash"])
    assert not audit.verify_audit_log(dict(row, receipt_id="modified"), row["confirmation_hash"])
    print("verified")
elif "handoff" in args:
    event = receipt_event(args["row"], args["handoff"], args["reviewer"])
    print(json.dumps({"event": event, "signature": audit.sign_audit_log(event)}))
else:
    body, digest = build_package(args["row"], lambda _: b"sample")
    with ZipFile(io.BytesIO(body)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["reference"] == "TEST" and manifest["portal"] == "fixture"
        assert manifest["proposal_sha256"] == sha(archive.read("proposal.json"))
        assert archive.read("files/1-fixture.txt") == b"sample"
    print(digest)
