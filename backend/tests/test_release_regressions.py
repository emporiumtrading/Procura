"""Integration boundaries with synthetic providers. No credentials or real portal."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from backend.tasks import discovery
from backend.tasks.follow_ups import _check_opportunity_status
from backend.ai.proposal_generator import generate_full_proposal
from backend.automation.submission_engine import build_package, sha


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["empty", "outage", "partial", "write_failure"])
async def test_discovery_keeps_last_good_on_errors(mode):
    tables = {name: MagicMock() for name in ("connectors", "discovery_runs", "opportunities")}
    db = NS(table=tables.__getitem__)
    run = tables["discovery_runs"]
    run.insert.return_value.execute.return_value.data = [{"id": "r"}]
    feed = tables["connectors"]
    feed.select.return_value.eq.return_value.execute.return_value.data = [{"id": "c"}]
    if mode == "write_failure":
        tables["opportunities"].select.return_value.eq.return_value.execute.side_effect = RuntimeError()
    provider = MagicMock()
    provider.return_value.__aenter__.return_value.run_discovery = AsyncMock(return_value={
        "success": mode != "outage", "errors": ["partial"] if mode == "partial" else [],
        "opportunities": [{"external_ref": "fixture"}] if mode == "write_failure" else [],
    })
    with patch.dict(discovery.CONNECTORS, {"fixture": (provider, None)}), \
         patch.object(discovery, "get_supabase_client", return_value=db), \
         patch("backend.routers.company_profile.get_company_profile", return_value={}):
        if mode == "outage":
            with pytest.raises(RuntimeError, match="Source did not complete"):
                await discovery._run_discovery("fixture", 1, "test")
        else:
            result = await discovery._run_discovery("fixture", 1, "test")
            assert result["success"] == (mode == "empty")
    assert feed.update.called == (mode == "empty")
    row = run.update.call_args.args[0]
    assert row["status"] == ("success" if mode == "empty" else "failed")
    assert row["errors"] == (0 if mode == "empty" else 1)


@pytest.mark.asyncio
async def test_follow_up_unsupported_and_timeout():
    db = MagicMock()
    record = db.table.return_value.select.return_value.eq.return_value.single.return_value.execute.return_value
    record.data = {"source": "fixture"}
    assert (await _check_opportunity_status("test", db))["status"] == "unsupported"
    record.data = {"source": "sam.gov", "raw_data": {"noticeId": "test", "postedDate": "2026-01-01"}}
    with patch("backend.api_keys.get_api_key", return_value="synthetic"), \
         patch("httpx.AsyncClient.get", new=AsyncMock(side_effect=TimeoutError)):
        assert (await _check_opportunity_status("test", db))["status"] == "unavailable"


@pytest.mark.asyncio
async def test_mock_proposal_sections():
    with patch("backend.ai.proposal_generator.LLMClient") as client:
        client.return_value.complete = AsyncMock(return_value="Synthetic section")
        sections = await generate_full_proposal({"title": "Test", "external_ref": "T"}, {})
        assert len(sections) == 5
        assert all(v["status"] == "generated" for v in sections.values()), sections
        client.return_value.complete.side_effect = RuntimeError("offline")
        failed = await generate_full_proposal({}, {}, sections=["cover_letter"])
        assert failed["cover_letter"]["status"] == "error"


def test_recoverable_readiness(test_app, mock_supabase):
    with patch("backend.database.get_supabase_client", side_effect=RuntimeError("unavailable")):
        assert test_app.get("/health").status_code == 503
        assert test_app.get("/live").status_code == 200
    with patch("backend.database.get_supabase_client", return_value=mock_supabase):
        assert test_app.get("/health").status_code == 200


def test_dry_run_read_only(test_app, mock_supabase):
    row = {"id": "s", "title": "draft", "portal": "fixture", "status": "draft", "package_version": 1,
           "approval_status": "complete", "due_date": "2027-01-01", "opportunity": {"external_ref": "t"},
           "files": [], "proposal_sections": {"test": {"content": "demo", "status": "generated"}}}
    mock_supabase.query_builder.set_response(data=row)
    with patch("backend.routers.submissions.get_supabase_client") as service:
        result = test_app.post("/api/submissions/s/finalize?dry_run=true")
        assert result.json()["status"] == "simulated", result.text
        service.assert_not_called()


def test_library_attachment():
    doc = {"id": "library", "file_name": "sample.txt", "file_size": 5, "content_sha256": sha(b"hello"),
           "storage_path": "document-library/user/" + "a"*32, "uploaded_by": "user", "scan_status": "clean"}
    row = {"id": "s", "title": "draft", "portal": "fixture", "status": "draft", "package_version": 1,
           "approval_status": "complete", "due_date": "2027-01-01", "opportunity": {"external_ref": "t"},
           "files": [], "links": [{"document": doc}]}
    download = MagicMock(return_value=b"hello")
    build_package(row, download)
    download.assert_called_once_with(doc["storage_path"])
    doc["scan_status"] = "pending"
    with pytest.raises(ValueError):
        build_package(row, download)


@pytest.mark.asyncio
async def test_qualified_notice_and_malformed_provider():
    from backend.ai.qualification import qualify_opportunity
    marker = "synthetic-portal-key-123"
    notice = {"title": "Pilot", "external_ref": "TEST", "credentials": {"password": marker}}
    with patch("backend.ai.qualification.get_supabase_client", return_value=MagicMock()), \
         patch("backend.routers.company_profile.get_company_profile", return_value={}), \
         patch("backend.ai.qualification.get_llm_client") as factory:
        client = factory.return_value
        client.analyze_json = AsyncMock(return_value={"fit_score": 87, "effort_score": 32, "urgency_score": 45})
        assert (await qualify_opportunity(notice))["fit_score"] == 87
        assert marker not in str(client.analyze_json.call_args)
        client.analyze_json.return_value = {"fit_score": "not a number"}
        with pytest.raises(RuntimeError, match="unavailable"):
            await qualify_opportunity(notice)
        client.analyze_json.side_effect = TimeoutError()
        with pytest.raises(RuntimeError, match="unavailable"):
            await qualify_opportunity(notice)


@pytest.mark.parametrize("result", [{"success": False, "status": "partial"}, {}, {"success": "yes"}, None])
def test_failed_scheduled_task_does_not_refresh(result):
    from backend.tasks.celery_app import record_job
    with patch("redis.from_url") as broker:
        record_job(sender=NS(name="backend.tasks.discovery.run_discovery_task"), args=["sam"],
                   state="SUCCESS", retval=result)
        broker.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["changed", "unchanged", "unavailable", "unsupported"])
async def test_manual_checks_do_not_assert_portal_outcomes(outcome):
    from backend.routers.follow_ups import trigger_manual_check
    db = MagicMock()
    table = db.table.return_value
    table.select.return_value.eq.return_value.single.return_value.execute.return_value.data = {
        "assigned_to": "officer", "opportunity_id": "opp", "checks_performed": 2}
    notice = {"status": outcome, "changed": outcome == "changed"}
    with patch("backend.tasks.follow_ups._check_opportunity_status", new=AsyncMock(return_value=notice)):
        result = await trigger_manual_check("tracker", db, {"id": "officer", "role": "contract_officer"})
    values = table.update.call_args.args[0]
    assert "portal_status" not in values
    assert result["success"] == ("last_checked_at" in values) == (outcome in {"changed", "unchanged"})


def test_queue_projection_matches_query():
    from backend.models import SubmissionListResponse
    item = dict(id="s", opportunity_id="opp", owner_id="owner", title="test", portal="fixture",
                status="draft", approval_status="pending", due_date="2027-01-01",
                created_at="2026-12-29T00:00:00Z", updated_at="2026-12-29T00:00:00Z",
                opportunity=dict(id="opp", title="title", external_ref="T", agency="Test"),
                owner=dict(id="owner", email="test@example.invalid", full_name=None))
    assert SubmissionListResponse(success=True, data=[item], total=1).data[0].opportunity.external_ref == "T"


@pytest.mark.asyncio
async def test_incomplete_generation_keeps_reviewed_content():
    from backend.routers.submissions import generate_full_proposal as generate
    from fastapi import HTTPException
    db = MagicMock()
    table = db.table.return_value
    table.select.return_value.eq.return_value.single.return_value.execute.return_value.data = {
        "owner_id": "officer", "opportunity_id": "opp", "package_version": 1}
    with patch("backend.routers.company_profile.get_company_profile", return_value={}), \
         patch("backend.ai.proposal_generator.generate_full_proposal",
               new=AsyncMock(return_value={"cover_letter": {"status": "error"}})):
        with pytest.raises(HTTPException) as exc:
            await generate("s", NS(provider=None, sections=["cover_letter"]), db,
                           {"id": "officer", "role": "contract_officer"})
        assert exc.value.status_code == 503
        table.update.assert_not_called()


@pytest.mark.asyncio
async def test_unknown_portal_is_never_contacted():
    from backend.routers.connectors import _run_connector_test
    with patch("httpx.AsyncClient") as http:
        result = await _run_connector_test({"name": "unapproved", "portal_url": "https://example.invalid"}, {})
        assert result[0] is False
        http.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("reply,valid", [({"ready": True}, True), ({"ready": 1}, False),
                                        ({"ready": False}, False), ("connected", False), (None, False)])
async def test_admin_and_settings_share_structured_check(reply, valid):
    from backend.routers.admin import test_ai_connection
    from backend.routers.settings import test_api_key
    client = NS(provider="google", model="synthetic", analyze_json=AsyncMock(return_value=reply))
    with patch("backend.ai.llm_client.get_llm_client", return_value=client), \
         patch("backend.routers.settings.get_api_key", return_value="synthetic"):
        results = [await test_ai_connection({}), await test_api_key("GOOGLE_API_KEY", {})]
        assert results[0] == results[1]
        assert results[0]["success"] is valid
        client.analyze_json.side_effect = RuntimeError("synthetic-sensitive-detail")
        failed = await test_ai_connection({})
        assert failed["success"] is False and "synthetic-sensitive-detail" not in str(failed)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["ok", "model_error", "missing_row", "write_error"])
async def test_manual_qualification_records_partial_failure(mode):
    from backend.routers import opportunities
    table = MagicMock()
    rows = table.select.return_value.in_.return_value.execute.return_value
    rows.data = [] if mode == "missing_row" else [{"id": "fixture"}]
    table.update.return_value.eq.return_value.execute.return_value.data = [] if mode == "write_error" else rows.data
    ai = AsyncMock(return_value={"fit_score": 12, "effort_score": 1, "urgency_score": 2})
    if mode == "model_error":
        ai.side_effect = TimeoutError()
    with patch.object(opportunities, "get_supabase_client", return_value=NS(table=lambda _:table)), \
         patch("backend.routers.company_profile.get_company_profile", return_value={}), \
         patch("backend.ai.qualification.is_prefilter_pass", return_value=True), \
         patch("backend.ai.qualification.qualify_opportunity", new=ai), \
         patch("backend.workflows.pipeline.run_pipeline", new=AsyncMock()):
        await opportunities._track_qualification(["fixture"], "user", "r")
    state = table.update.call_args.args[0]
    assert state["status"] == ("success" if mode == "ok" else "failed")
    assert state["errors"] == int(mode != "ok")


def test_job_monitor_alert_transitions():
    from backend.job_monitor import Monitor, probe
    monitor = Monitor()
    with patch("backend.job_monitor.HTTPConnection") as conn:
        response = conn.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"mode":"manual"}'
        offline = probe()
        assert offline == ("monitor-unavailable",)
        assert monitor.update(offline, 0)["event"] == "stale"
        assert monitor.update(offline, 899) is None
        assert monitor.update(offline, 900)["event"] == "stale"
        assert monitor.update((), 901)["event"] == "recovered"
        assert monitor.update((), 902) is None


@pytest.mark.parametrize("mode", ["foreign", "absent", "pending", "changed", "offline", "ok"])
def test_private_attachment_access(mode):
    import uuid
    from backend.routers.submissions import download_submission_file, HTTPException
    sid, fid = uuid.uuid4(), uuid.uuid4()
    db = MagicMock()
    owner = {"owner_id": "other" if mode == "foreign" else "owner"}
    record = {"storage_path": "submission-files/" + str(sid) + "/" + "a"*32,
              "content_sha256": sha(b"hello"), "file_size": 5,
              "scan_status": "pending" if mode == "pending" else "clean"}
    table = db.table.return_value.select.return_value.eq.return_value
    table.execute.return_value.data = [owner]
    table.eq.return_value.execute.return_value.data = [] if mode == "absent" else [record]
    with patch("backend.routers.submissions.get_supabase_client") as service:
        download = service.return_value.storage.from_.return_value.download
        download.return_value = b"other" if mode == "changed" else b"hello"
        if mode == "offline":
            download.side_effect = TimeoutError()
        user = {"id": "owner", "role": "contract_officer"}
        if mode == "ok":
            response = download_submission_file(sid, fid, db, user)
            assert response.body == b"hello"
            assert response.headers["cache-control"] == "no-store"
            download.assert_called_once_with(str(sid) + "/" + "a"*32)
            return
        with pytest.raises(HTTPException) as exc:
            download_submission_file(sid, fid, db, user)
        assert exc.value.status_code == {"foreign":404, "absent":404, "pending":409,
                                         "changed":409, "offline":503}[mode]
        if mode in ("foreign", "absent", "pending"):
            service.assert_not_called()


def test_workspace_attachment_preserves_digest_on_reload():
    from backend.models import SubmissionFileResponse

    record = dict(id="fixture", file_name="sample.txt", file_size=5,
                  storage_path="submission-files/fixture/test", scan_status="clean",
                  content_sha256=sha(b"hello"), created_at="2026-01-01T00:00:00Z")
    response = SubmissionFileResponse.model_validate(record).model_dump(mode="json")
    assert response["content_sha256"] == sha(b"hello")
    record.pop("content_sha256")
    record["scan_status"] = "quarantined"
    assert SubmissionFileResponse.model_validate(record).content_sha256 is None
