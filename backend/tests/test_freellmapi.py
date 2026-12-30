"""Synthetic HTTP contract tests only. No host credentials or external requests."""
import json
from unittest.mock import patch

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from backend.ai import freellmapi as gateway, llm_client, proposal_generator
from backend.config import Settings
from backend.model_registry import resolve_model
from backend.routers import settings as routes

KEY = "FREELLMAPI_API_KEY"
POLICY = "freellmapi/" + gateway.MODEL
CONFIG = dict(llm_provider="freellmapi", llm_model=gateway.MODEL, llm_temperature=0.2, llm_max_tokens=512)


@pytest.mark.parametrize("model", ["auto", "auto:profile", "*", "gemini-3.5-flash-lite", "gpt-4.1-mini"])
def test_no_alias_or_fallback(model):
    with pytest.raises(ValueError):
        resolve_model("freellmapi", model)
    with pytest.raises(ValueError):
        resolve_model("google", gateway.MODEL)


@pytest.mark.parametrize("field,value", [
    ("PROCURA_LLM_PROVIDER", "freellmapi"), ("PROCURA_APPROVED_MODEL", POLICY),
    ("PROCURA_FREELLMAPI_SANDBOX", True), (KEY, "synthetic"),
])
def test_production_refuses_gateway(field, value):
    with pytest.raises(ValidationError, match="sandbox is prohibited"):
        Settings(_env_file=None, ENVIRONMENT="production", **{field: value})


@pytest.mark.asyncio
async def test_sandbox_hidden_by_default(monkeypatch):
    monkeypatch.setattr(llm_client.settings, "PROCURA_FREELLMAPI_SANDBOX", False)
    with patch.object(routes, "key_statuses", return_value={k:{} for k in routes.MANAGED_KEYS}):
        assert KEY not in (await routes.list_api_keys({}))["keys"]
    with pytest.raises(HTTPException) as exc:
        await routes.update_general_settings(routes.GeneralSettingsUpdate(llm_provider="freellmapi"), {})
    assert exc.value.status_code == 422


@pytest.mark.parametrize("environment,opt_in,approval", [
    ("test", False, POLICY), ("production", True, POLICY), ("unrecognized", True, POLICY),
    ("staging", True, ""), ("staging", True, "freellmapi/auto"), ("staging", True, "google/" + gateway.MODEL),
])
def test_policy_before_token(monkeypatch, environment, opt_in, approval):
    monkeypatch.setattr(llm_client.settings, "ENVIRONMENT", environment)
    monkeypatch.setattr(llm_client.settings, "PROCURA_FREELLMAPI_SANDBOX", opt_in)
    monkeypatch.setattr(llm_client.settings, "PROCURA_APPROVED_MODEL", approval)
    with patch.object(llm_client, "model_settings", return_value=CONFIG), patch.object(llm_client, "get_api_key") as key:
        with pytest.raises(RuntimeError):
            llm_client.LLMClient()
        key.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [
    "valid", "timeout", "redirect", "auth", "rate", "server", "wrong-route", "missing-route",
    "wrong-model", "empty", "truncated", "tools", "refusal", "many", "malformed", "large", "html",
])
async def test_gateway_transport(case, monkeypatch):
    monkeypatch.setattr(llm_client.settings, "PROCURA_FREELLMAPI_SANDBOX", True)
    monkeypatch.setattr(llm_client.settings, "PROCURA_APPROVED_MODEL", POLICY)
    calls = []

    def reply(request):
        calls.append(request)
        if case == "timeout":
            raise httpx.ReadTimeout("sensitive upstream detail")
        message = {"role":"assistant", "content":'{"ready":true}'}
        if case == "tools":
            message["tool_calls"] = [{"id":"unexpected"}]
        if case == "refusal":
            message["refusal"] = "unavailable"
        if case == "empty":
            message["content"] = " "
        choice = {"finish_reason": "length" if case == "truncated" else "stop", "message": message}
        body = {"model": "other" if case == "wrong-model" else gateway.MODEL,
                "choices": [choice] * (2 if case == "many" else 1)}
        headers = {"Content-Type":"application/json","X-Routed-Via":"custom/" + gateway.MODEL}
        if case == "wrong-route":
            headers["X-Routed-Via"] = "other/" + gateway.MODEL
        if case == "missing-route":
            headers.pop("X-Routed-Via")
        if case == "html":
            headers["Content-Type"] = "text/html"
        if case == "redirect":
            headers["Location"] = "https://unrelated.invalid/"
        code = {"redirect":307, "auth":401, "rate":429, "server":503}.get(case,200)
        content = {"malformed":"{", "large":" " * gateway.MAX_BYTES + json.dumps(body)}.get(case,json.dumps(body))
        return httpx.Response(code, headers=headers, content=content)

    real = httpx.Client
    with patch.object(llm_client, "model_settings", return_value=CONFIG), \
         patch.object(llm_client, "get_api_key", return_value="sandbox-only") as key, \
         patch.object(httpx, "Client", side_effect=lambda **kw: real(transport=httpx.MockTransport(reply), **kw)) as client:
        response = await routes.test_api_key(KEY, {})
    key.assert_called_once_with(KEY)
    client.assert_called_once_with(trust_env=False, follow_redirects=False, timeout=20)
    assert len(calls) == 1 and str(calls[0].url) == gateway.ENDPOINT
    assert calls[0].headers["authorization"] == "Bearer sandbox-only"
    assert json.loads(calls[0].content)["model"] == gateway.MODEL
    assert response["success"] is (case == "valid")
    if case != "valid":
        assert response == {"success":False, "error":"Provider unavailable"}


@pytest.mark.asyncio
async def test_no_inferred_delegation_in_proposal_instructions():
    from unittest.mock import AsyncMock
    client = AsyncMock()
    client.complete.return_value = "Synthetic"
    await proposal_generator.generate_section("management_plan", {}, {}, client=client)
    assert "Participation does not establish supervision" in client.complete.call_args.args[0]
