"""Network-free contract tests. Run from the repository root with Python 3.11."""
import asyncio
from datetime import datetime, timezone
import io
import json
import runpy
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.automation.submission_engine import build_package, receipt_event, sha
from backend.job_monitor import Monitor, UploadMonitor, probe_uploads
from backend.model_registry import DEFAULTS, resolve_model
from backend.readiness import readiness, job_freshness
from backend.scanner import definition_state, scanner_state
from scripts.ci_image import config_digest
from scripts.ci_wheels import RUNTIME, TEST, parse_lock, compare, verify_inventory

notices = NS(**runpy.run_path("backend/tasks/notices.py"))


class WheelContracts(unittest.TestCase):
    def test_runtime_excludes_test_tools(self):
        runtime = parse_lock(RUNTIME.read_text())
        tests = parse_lock(TEST.read_text(), tests=True)
        self.assertFalse(runtime.keys() & tests.keys())
        self.assertTrue({"pytest", "pytest-asyncio"} <= tests.keys())
        family = ("supabase", "postgrest", "realtime", "storage3", "supabase-auth", "supabase-functions")
        self.assertEqual(len({runtime[name][0] for name in family}), 1)

    def test_missing_or_ambiguous_pin_rejected(self):
        line = "example==1.0 --hash=sha256:" + "a" * 64
        for invalid in ("example==1.0", "example>=1", line[:-1], line + "\n" + line):
            with self.assertRaises(ValueError):
                parse_lock(invalid)
        with self.assertRaises(ValueError):
            parse_lock(line, tests=True)

    def test_wheel_substitution_rejected(self):
        expected = {"example": ("1.0", "a" * 64)}
        compare(expected, expected.copy())
        for changed in (("1.0", "b" * 64), ("2.0", "a" * 64)):
            with self.assertRaises(ValueError):
                compare(expected, {"example": changed})

    def test_installed_image_must_match(self):
        pins = {"example-name": ("1.0", "a" * 64)}
        inventory = "Example_Name==1.0\npip==26.0\n"
        verify_inventory(pins, inventory)
        for invalid in ("", inventory + "pytest==8.4.2", inventory + "example-name==1.0",
                        inventory.replace("1.0", "1.1")):
            with self.assertRaises(ValueError):
                verify_inventory(pins, invalid)


class Contracts(unittest.TestCase):
    def setUp(self):
        self.file = dict(id="3", storage_path="submission-files/demo/" + "a"*32,
                         file_size=3, file_name="review.pdf", content_sha256=sha(b"pdf"), scan_status="clean")
        self.row = dict(id="demo", title="Example", portal="fixture", opportunity={"external_ref": "ref"},
                        due_date="2027-02-01", package_version=2, approval_status="complete", status="draft",
                        files=[self.file], proposal_sections={"cover": {"status": "generated", "content": "OK"}})

    def test_repeatable_export(self):
        body, digest = build_package(self.row, lambda _: b"pdf")
        self.assertEqual((body, digest), build_package(self.row, lambda _: b"pdf"))
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual(sha(z.read("proposal.json")), manifest["proposal_sha256"])
            self.assertEqual(z.read("files/1-review.pdf"), b"pdf")
        self.assertEqual(sha(body), digest)

    def test_unsafe_attachment_states(self):
        for change in [dict(file_size=4), dict(scan_status="pending"), dict(storage_path="local"),
                       dict(content_sha256="wrong"), dict(storage_path="submission-files/other/"+"a"*32)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                build_package(dict(self.row, files=[dict(self.file, **change)]), lambda _: b"pdf")

    def test_unapproved_or_incomplete_package(self):
        for change in [dict(approval_status="pending"), dict(status="submitted"), dict(status="rejected"),
                       dict(files=[], proposal_sections={}), dict(proposal_sections={"x":{"status":"error"}})]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                build_package(dict(self.row, **change), lambda _: b"pdf")

    def test_receipt_and_export_integrity(self):
        data = dict(id="job", submission_id="demo", package_version=2, package_sha256="a"*64,
                    state="needs_review", receipt="ref-123", reported_by="owner")
        for bad in [dict(receipt=None), dict(state="prepared"), dict(reported_by="admin"), dict(package_version=1)]:
            with self.assertRaises(ValueError):
                receipt_event(self.row, dict(data, **bad), "admin")
        event = receipt_event(self.row, data, "admin")
        with patch.dict(sys.modules, {"backend.config": NS(settings=NS(AUDIT_SIGNING_KEY="test-only"))}):
            audit = NS(**runpy.run_path("backend/security/audit.py"))
            signature = audit.sign_audit_log(event)
            saved = json.loads(json.dumps(dict(event, confirmation_hash=signature, timestamp="generated", id="db")))
            self.assertTrue(audit.verify_audit_log(saved, signature))
            self.assertFalse(audit.verify_audit_log(dict(saved, receipt_id="changed"), signature))

    def test_notice_identity(self):
        old = dict(noticeId="A", solicitationNumber="B", postedDate="2026-01-01", type="Award")
        self.assertEqual(notices.query_window(old)["noticeid"], "A")
        for records, state in [([], "unavailable"), ([old,old], "unavailable"),
                               ([dict(old,noticeId="B")], "unavailable"), ([old], "unchanged"),
                               ([dict(old,type="Amendment")], "changed")]:
            self.assertEqual(notices.compare_notice(old, records)[0]["status"], state)

    def test_provider_registry(self):
        for provider, default in DEFAULTS.items():
            self.assertEqual(resolve_model(provider, ""), default)
            if provider == "freellmapi":
                with self.assertRaises(ValueError):
                    resolve_model(provider, "gemini-2.0-flash")
            else:
                self.assertEqual(resolve_model(provider, "gemini-2.0-flash"), default)
            with self.assertRaises(ValueError):
                resolve_model(provider, "unqualified-model")

    def test_independent_alerts(self):
        uploads, jobs = UploadMonitor(), Monitor()
        self.assertEqual(uploads.update("current", 0)["event"], "ready")
        self.assertEqual(jobs.update(("discovery",), 1)["event"], "stale")
        self.assertEqual(uploads.update("disabled", 8),
                         {"component":"procura-uploads", "event":"blocked", "state":"disabled"})
        self.assertIsNone(uploads.update("disabled", 907))
        self.assertEqual(jobs.update(("discovery",), 901)["event"], "stale")
        self.assertEqual(uploads.update("disabled", 908)["event"], "blocked")
        self.assertEqual(uploads.update("unverified", 909)["event"], "blocked")
        self.assertEqual(uploads.update("current", 910)["event"], "recovered")
        self.assertIsNone(uploads.update("current", 1900))
        self.assertEqual(jobs.update((), 1900)["event"], "recovered")

    def test_upload_monitor_rejects_invalid_responses(self):
        with patch("backend.job_monitor.HTTPConnection") as connect:
            conn = connect.return_value
            response = conn.getresponse.return_value
            for code, status, db, state, expected in [
                (200, "healthy", "connected", "current", "current"),
                (200, "degraded", "connected", "current", "current"),
                (200, "degraded", "connected", "disabled", "disabled"),
                (200, "degraded", "connected", "unverified", "unverified"),
                (200, "healthy", "connected", "disabled", "monitor-unavailable"),
                (200, "degraded", "connected", "private detail", "monitor-unavailable"),
                (503, "degraded", "connected", "current", "monitor-unavailable"),
                (200, "healthy", "unavailable", "current", "monitor-unavailable"),
            ]:
                response.status = code
                body = {"status":status, "checks":{"database":db, "uploads":state}}
                response.read.return_value = json.dumps(body).encode()
                self.assertEqual(probe_uploads(), expected)
            for raw in (b"null", b"{}", b"bad", b" "*8193):
                response.read.return_value = raw
                self.assertEqual(probe_uploads(), "monitor-unavailable")
            conn.request.side_effect = TimeoutError("private detail")
            self.assertEqual(probe_uploads(), "monitor-unavailable")
            self.assertEqual(conn.close.call_count, conn.request.call_count)

    def test_recovery(self):
        config=NS(ENVIRONMENT="test",SCHEDULED_DISCOVERY=False,REDIS_URL="",CLAMD_HOST="",is_production=False)
        db = MagicMock()
        for get_db, status in [(lambda: None,503), (lambda:db,200)]:
            self.assertEqual(asyncio.run(readiness(config, get_db, None))[1], status)
        config.SCHEDULED_DISCOVERY=True
        self.assertEqual(asyncio.run(readiness(config, lambda:db, None))[1], 503)
        redis = MagicMock()
        for stamp, state in [(None,"stale"),(time.time()-10000,"stale"),(time.time(),"fresh")]:
            redis.get.return_value=stamp
            self.assertEqual(job_freshness(redis, {"test":{"schedule":60}})["test"],state)

    def test_definition_age(self):
        now = datetime(2026,12,30,0,0,0,tzinfo=timezone.utc)
        for raw, expected in [(b"ClamAV 1.5.0/123/Mon Dec 28 00:00:00 2026", "current"),
                              (b"ClamAV 1.5.0/123/Sun Dec 27 23:59:59 2026", "stale"),
                              (b"ClamAV 1.5.0/123/Wed Dec 30 00:00:01 2026", "unverified"),
                              (b"ClamAV 1.5.0/0/Mon Dec 28 12:00:00 2026", "unverified"),
                              (b"ClamAV 1.5.0", "unverified"), (b"COMMAND UNAVAILABLE","unverified"),
                              (b"ClamAV 1.5.0/1/bad", "unverified"), (b"\xff","unverified")]:
            self.assertEqual(definition_state(raw, now, 48), expected)

    def test_scanner_probe(self):
        config = NS(CLAMD_HOST="fake", CLAMD_PORT=3310, CLAMD_MAX_AGE_HOURS=48)
        with patch("socket.create_connection") as connection:
            client = connection.return_value.__enter__.return_value
            stream = client.makefile.return_value.__enter__.return_value
            for reply, state in [(b"ClamAV 1.5.0\0","unverified"), (b"partial", "unavailable"),
                                 (b"x"*1025+b"\0","unavailable")]:
                stream.read.side_effect = io.BytesIO(reply).read
                self.assertEqual(scanner_state(config), state)
                client.sendall.assert_called_with(b"zVERSION\0")
            connection.side_effect = TimeoutError()
            self.assertEqual(scanner_state(config), "unavailable")
        config.CLAMD_HOST = None
        self.assertEqual(scanner_state(config), "disabled")

    def test_scanner_fails_closed(self):
        class Rejected(Exception):
            pass
        with patch.dict(sys.modules, {"backend.config":NS(settings=NS(CLAMD_HOST="fake",CLAMD_PORT=0)),
                 "backend.database":NS(get_supabase_client=lambda:None), "fastapi":NS(HTTPException=Rejected)}):
            with patch("socket.create_connection") as connection, patch("backend.scanner.scanner_state") as probe:
                uploads=NS(**runpy.run_path("backend/security/uploads.py"))
                for state in ["stale", "disabled", "unverified", "unavailable"]:
                    probe.return_value = state
                    with self.assertRaises(Rejected):
                        uploads.scan(b"sample")
                    connection.assert_not_called()
                probe.return_value = "current"
                stream=connection.return_value.__enter__.return_value.makefile.return_value.__enter__.return_value
                for verdict in [b"stream: sample FOUND\0", b"ERROR\0", b"", b"stream: OK", b"x"*1025]:
                    stream.read.side_effect=io.BytesIO(verdict).read
                    with self.assertRaises(Rejected):
                        uploads.scan(b"sample")
                stream.read.side_effect=io.BytesIO(b"stream: OK\0").read
                uploads.scan(b"sample")
                connection.side_effect=TimeoutError()
                with self.assertRaises(Rejected):
                    uploads.scan(b"sample")

    def test_image_evidence(self):
        config = json.dumps({"rootfs":{"diff_ids":["example"]}}).encode()
        name = "blobs/sha256/" + sha(config)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image.tar"
            def write_image(data, layers):
                entries = [{"Config":name, "Layers":layers}]
                with tarfile.open(path, "w") as archive:
                    for key, value in [(name,data), ("manifest.json",json.dumps(entries).encode())]:
                        info = tarfile.TarInfo(key)
                        info.size = len(value)
                        archive.addfile(info,io.BytesIO(value))
            write_image(config, ["one"])
            self.assertEqual(config_digest(path, {}), "sha256:" + sha(config))
            with self.assertRaises(ValueError):
                config_digest(path, {"containerimage.config.digest":"wrong"})
            write_image(config, [])
            with self.assertRaises(ValueError):
                config_digest(path, {})
            write_image(config+b" ", ["one"])
            with self.assertRaises(ValueError):
                config_digest(path, {})

    def test_release_config(self):
        self.assertNotIn("e2e=1", Path("lib/AuthContext.tsx").read_text())
        self.assertNotIn("COPY . ", Path("backend/Dockerfile").read_text())
        self.assertIn("**", Path("backend/.dockerignore").read_text())
        self.assertNotIn("browser_use", Path("backend/automation/submission_engine.py").read_text())
        cfg=json.loads(Path("vercel.json").read_text())
        self.assertIn("https://procura-backend-ozd2.onrender.com",str(cfg["headers"]))


if __name__ == "__main__":
    unittest.main()
