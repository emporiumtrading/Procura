"""Model selection, cache use, and incomplete operations with synthetic data only."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from backend.ai import qualification, proposal_generator
from backend.routers import opportunities, settings
from backend.tasks import discovery


@pytest.mark.parametrize("score", [True, None, 101, -0.1, float("inf"), float("nan"), "82"])
def test_invalid_scores_are_never_clamped_to_success(score):
    with pytest.raises(ValueError):
        qualification._checked_scores({"fit_score":score, "effort_score":32, "urgency_score":10})


@pytest.mark.asyncio
async def test_stored_score_cannot_bypass_cache_validation():
    table = MagicMock()
    row = {"id":"opp", "fit_score":73}
    table.select.return_value.eq.return_value.single.return_value.execute.return_value.data = row
    with patch.object(qualification, "qualify_opportunity", new=AsyncMock(side_effect=RuntimeError())) as engine:
        with pytest.raises(HTTPException) as exc:
            await opportunities.qualify_opportunity("opp", False, NS(table=lambda _:table), {})
        assert exc.value.status_code == 503
        engine.assert_awaited_once_with(row, force_refresh=False)
        table.update.assert_not_called()


@pytest.mark.asyncio
async def test_profile_cache_criteria_and_corrupt_score():
    query = MagicMock()
    query.eq.return_value = query
    query.order.return_value.limit.return_value.execute.return_value.data = [{"response":{"fit_score":82}}]
    db = MagicMock()
    db.table.return_value.select.return_value = query
    scores = {"fit_score":48, "effort_score":70, "urgency_score":20}
    client = NS(provider="google", model="fixture-v1", analyze_json=AsyncMock(return_value=scores))
    with patch.object(qualification,"get_supabase_client",return_value=db), \
         patch.object(qualification,"get_llm_client",return_value=client), \
         patch("backend.routers.company_profile.get_company_profile") as profile:
        for name in ["Example A","Example B"]:
            profile.return_value = {"company_name":name,"past_performance":[{"value":None}]}
            actual = await qualification.qualify_opportunity({"id":"opp","title":"Example"})
            assert actual["fit_score"] == 48
    filters = [c.args for c in query.eq.call_args_list]
    assert ("provider","google") in filters and ("model","fixture-v1") in filters
    assert len({v for k,v in filters if k == "prompt_hash"}) == 2
    assert client.analyze_json.await_count == 2


@pytest.mark.asyncio
async def test_unconfirmed_settings_save_is_unavailable():
    db = MagicMock()
    upsert = db.table.return_value.upsert
    upsert.return_value.execute.return_value.data = [{"key":"llm_provider","value":"google"}]
    body = settings.GeneralSettingsUpdate(llm_provider="google",llm_temperature=0.4)
    with patch("backend.database.get_supabase_client",return_value=db):
        with pytest.raises(HTTPException) as exc:
            await settings.update_general_settings(body, {"id":"test"})
        assert exc.value.status_code == 503
    upsert.assert_called_once()
    assert {row["key"] for row in upsert.call_args.args[0]} == {"llm_provider","llm_model","llm_temperature"}


@pytest.mark.asyncio
async def test_do_not_change_provider_or_save_empty_sections():
    with patch.object(proposal_generator,"LLMClient") as client:
        client.return_value.provider = "google"
        client.return_value.complete = AsyncMock(return_value="   ")
        with pytest.raises(ValueError):
            await proposal_generator.generate_section("cover_letter", {}, {}, provider="openai")
        client.return_value.complete.assert_not_called()
        result = await proposal_generator.generate_full_proposal({}, {})
        assert len(result) == 5 and all(section["status"] == "error" for section in result.values())
        assert client.call_count == 2  # One per request, including all five sections.


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["missing_row", "empty_update", "missing_score"])
async def test_scheduled_writes_must_return_evidence(failure):
    tables = {k:MagicMock() for k in ["discovery_runs","opportunities","connectors"]}
    run, opp, feed = tables.values()
    run.insert.return_value.execute.return_value.data = [{"id":"run"}]
    feed.select.return_value.eq.return_value.execute.return_value.data = [{"id":"source"}]
    selected = opp.select.return_value
    selected.eq.return_value.execute.return_value.data = [{"id":"x", "fit_score":None}]
    selected.in_.return_value.execute.return_value.data = [] if failure == "missing_row" else [{"id":"x"}]
    writes = [NS(data=[])] if failure == "empty_update" else [NS(data=[{"id":"x"}]), NS(data=[])]
    opp.update.return_value.eq.return_value.execute.side_effect = writes
    source = MagicMock()
    source.return_value.__aenter__.return_value.run_discovery = AsyncMock(return_value={
        "success":True,"opportunities":[{"external_ref":"SYN-001"}]})
    with patch.dict(discovery.CONNECTORS, {"fixture":(source,None)}), \
         patch.object(discovery,"get_supabase_client",return_value=NS(table=tables.__getitem__)), \
         patch("backend.routers.company_profile.get_company_profile",return_value={}), \
         patch.object(qualification,"is_prefilter_pass",return_value=True), \
         patch.object(qualification,"qualify_opportunity",new=AsyncMock(return_value={"fit_score":42})), \
         patch("backend.workflows.pipeline.run_pipeline", new=AsyncMock()) as pipeline:
        result = await discovery._run_discovery("fixture", 1, "synthetic")
    assert result == {"success":False, "status":"partial", "errors":1}
    feed.update.assert_not_called()
    pipeline.assert_not_awaited()
