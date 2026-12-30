"""CI only. Exercise the installed SDK and database with deterministic offline replies."""
import json
import os
import socket
from unittest.mock import patch

import httpx
from fastapi import HTTPException


async def rehearse(oid, sid, officer):
    if (os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or os.environ.get("SUPABASE_URL") != "http://127.0.0.1:54321"):
        raise RuntimeError("Use the isolated CI database only")

    from backend.ai.llm_client import check_structured_connection, settings
    from backend.ai.proposal_generator import SECTION_NAMES
    from backend.ai.qualification import qualify_opportunity
    from backend.database import get_supabase_user_client
    from backend.model_registry import DEFAULTS
    from backend.routers.settings import test_api_key as test_provider
    from backend.routers.submissions import generate_full_proposal, GenerateProposalRequest

    db = get_supabase_user_client(officer["token"])
    actor = {"id": officer["id"], "role": "contract_officer"}
    model = DEFAULTS["google"]
    notice = db.table("opportunities").select("*").eq("id", oid).single().execute().data
    notice["credentials"] = {"marker": "DO-NOT-INCLUDE"}
    sample = {
        "cover_letter": "We offer to review the records described in SYN-001 for Fixture.",
        "executive_summary": "We will reconcile the inventory and report any records lacking an owner.",
        "technical_approach": "We will compare each listed file with the inventory and verify its digest.",
        "management_plan": "The lead will review exceptions weekly with the designated contact.",
        "past_performance": "No past contract history was supplied. The reviewer must confirm experience.",
    }
    answers = []
    previous_send = httpx.Client.send
    original_connect = socket.socket.connect

    def local_connect(sock, address):
        if address != ("127.0.0.1", 54321):
            raise RuntimeError("Only local database traffic is permitted")
        return original_connect(sock, address)


    def synthetic_send(client, request, **kwargs):
        if (request.url.scheme, request.url.host, request.url.port) == ("http", "127.0.0.1", 54321):
            return previous_send(client, request, **kwargs)
        assert request.url.host == "generativelanguage.googleapis.com"
        assert request.url.path.endswith("/models/" + model + ":generateContent")
        payload = json.loads(request.content)
        prompt = payload["contents"][0]["parts"][0]["text"]
        assert "DO-NOT-INCLUDE" not in prompt and "fixture-key" not in prompt
        marker, text, finish = answers.pop(0)
        assert marker in prompt
        return httpx.Response(200, request=request, json={"candidates": [{
            "content": {"role":"model", "parts":[{"text":text}]}, "finishReason":finish
        }]})

    def snapshot():
        return db.table("submissions").select("proposal_sections,package_version").eq(
            "id", sid).single().execute().data

    with patch.object(socket.socket, "connect", local_connect), \
         patch.object(httpx.Client, "send", synthetic_send), \
         patch("backend.ai.llm_client.get_api_key", return_value="fixture-key") as key, \
         patch.object(settings, "PROCURA_APPROVED_MODEL", ""):
        assert (await check_structured_connection())["success"] is False
        with patch("backend.routers.settings.get_api_key") as early_read:
            assert (await test_provider("GOOGLE_API_KEY", {}))["success"] is False
            early_read.assert_not_called()
        key.assert_not_called()
        settings.PROCURA_APPROVED_MODEL = "google/" + model
        print("PASS unapproved model blocked before credential access, synthetic approval scoped to fixture")
        answers.append(('"ready":true', '{"ready":true}', "STOP"))
        ready = await test_provider("GOOGLE_API_KEY", {})
        key.assert_called_once_with("GOOGLE_API_KEY")
        print("PASS Settings connection honors policy before key lookup and reads the approved credential once")
        assert ready["success"] and ready["model"] == model and not answers
        scores = {"fit_score": 81, "effort_score": 32, "urgency_score": 10}
        answers.append((notice["title"], json.dumps(scores), "STOP"))
        assert (await qualify_opportunity(notice))["fit_score"] == 81
        assert not answers
        assert (await qualify_opportunity(notice))["fit_score"] == 81
        answers.append(("Amended fixture", json.dumps(dict(scores, fit_score=52)), "STOP"))
        assert (await qualify_opportunity(dict(notice,title="Amended fixture")))["fit_score"] == 52
        assert not answers
        print("PASS SDK model selection, structured response, database cache hit and changed notice",flush=True)

        for key in SECTION_NAMES:
            answers.append((key.replace("_"," ").title(), sample[key], "STOP"))
        before = snapshot()
        await generate_full_proposal(sid, GenerateProposalRequest(), db, actor)
        saved = snapshot()
        assert not answers and saved["package_version"] == before["package_version"] + 1
        assert {k:v["content"] for k,v in saved["proposal_sections"].items()} == sample
        answers.extend([("Cover Letter","A partial replacement","STOP"),
                        ("Executive Summary","Truncated","MAX_TOKENS")])
        try:
            await generate_full_proposal(sid, GenerateProposalRequest(
                sections=["cover_letter","executive_summary"]), db, actor)
        except HTTPException as exc:
            assert exc.status_code == 503
        else:
            raise AssertionError("Incomplete proposal was accepted")
        assert not answers and snapshot() == saved
        print("PASS five-section synthetic proposal, rejected truncated generation and unchanged draft",flush=True)
