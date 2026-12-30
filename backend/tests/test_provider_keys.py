"""Provider state, rotation and disclosure controls. No provider traffic."""
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from backend import api_keys
from backend.model_registry import DEFAULTS
from backend.routers import admin, settings
from backend.security.vault import encrypt_credentials

KEY = "GOOGLE_API_KEY"


def records(*values):
    return NS(data=[{"key": "api_key." + KEY, "value": value} for value in values])


@pytest.mark.parametrize("bad", [None, "not a record", records("invalid"), records("x", "y"), TimeoutError()])
def test_bad_store_never_selects_another_credential(bad, monkeypatch):
    monkeypatch.setattr(api_keys.settings, KEY, "environment-only")
    monkeypatch.setenv("GEMINI_API_KEY", "alternative")
    with patch("backend.database.get_supabase_client") as client:
        execute = client.return_value.table.return_value.select.return_value.in_.return_value.execute
        execute.side_effect = [bad]
        assert api_keys.get_api_key(KEY) is None


def test_next_operation_observes_rotation_removal_and_recovery(monkeypatch):
    monkeypatch.setattr(api_keys.settings, KEY, "environment-only")
    monkeypatch.setattr(api_keys.settings, "VAULT_ENCRYPTION_KEY", Fernet.generate_key().decode())
    initial, rotated = [encrypt_credentials({"value": s}) for s in ("first", "second")]
    with patch("backend.database.get_supabase_client") as client:
        execute = client.return_value.table.return_value.select.return_value.in_.return_value.execute
        execute.side_effect = [records(initial), records(rotated), TimeoutError(), records(rotated), records()]
        assert [api_keys.get_api_key(KEY) for _ in range(5)] == [
            "first", "second", None, "second", "environment-only"]


@pytest.mark.parametrize("operation", ["write", "remove"])
def test_unconfirmed_key_write_never_reports_success(operation, monkeypatch):
    monkeypatch.setattr(api_keys.settings, "VAULT_ENCRYPTION_KEY", Fernet.generate_key().decode())
    table = MagicMock()
    with patch("backend.database.get_supabase_client", return_value=NS(table=lambda _: table)):
        if operation == "write":
            table.upsert.return_value.execute.return_value = records("unexpected")
            assert not api_keys.store_api_key(KEY, "synthetic")
        else:
            table.delete.return_value.eq.return_value.execute.return_value = records()
            assert not api_keys.delete_api_key(KEY)


@pytest.mark.asyncio
async def test_missing_sdk_is_not_a_configured_provider():
    statuses = {name: {"configured":True} for name in api_keys.MANAGED_KEYS}
    config = {"llm_provider":"google", "llm_model":DEFAULTS["google"],
              "llm_max_tokens":2048, "llm_temperature":0.1}
    with patch("backend.api_keys.key_statuses", return_value=statuses), \
         patch.object(settings, "get_general_settings", return_value=config), \
         patch("importlib.util.find_spec", side_effect=lambda name: object() if name=="google.genai" else None):
        result = await admin.get_ai_config({})
    assert result["providers_available"] == {"google":True, "anthropic":False, "openai":False}


@pytest.mark.asyncio
async def test_provider_mismatch_rejected_in_new_settings():
    with pytest.raises(HTTPException) as exc:
        await settings.update_general_settings(settings.GeneralSettingsUpdate(
            llm_provider="google", llm_model=DEFAULTS["openai"]), {})
    assert exc.value.status_code == 422


@pytest.mark.parametrize("policy", ["", "*", "openai/" + DEFAULTS["openai"],
                                    "google/old-version", "google/" + DEFAULTS["google"] + " "])
@pytest.mark.asyncio
async def test_model_policy_applies_before_key_and_sdk(policy, monkeypatch):
    from backend.ai import llm_client
    monkeypatch.setattr(llm_client.settings, "PROCURA_APPROVED_MODEL", policy)
    config = dict(llm_provider="google", llm_model="", llm_max_tokens=100, llm_temperature=0.2)
    with patch.object(llm_client, "model_settings", return_value=config), \
         patch.object(llm_client.LLMClient, "_init_client") as init:
        with pytest.raises(RuntimeError, match="not approved"):
            llm_client.LLMClient()
        assert (await llm_client.check_structured_connection("google"))["success"] is False
        init.assert_not_called()


def test_model_policy_pins_resolved_identity(monkeypatch):
    from backend.ai import llm_client
    monkeypatch.setattr(llm_client.settings, "PROCURA_APPROVED_MODEL", "google/" + DEFAULTS["google"])
    config = dict(llm_provider="google", llm_model="", llm_max_tokens=100, llm_temperature=0.2)
    with patch.object(llm_client, "model_settings", return_value=config), \
         patch.object(llm_client.LLMClient, "_init_client") as init:
        assert llm_client.LLMClient().model == DEFAULTS["google"]
        with pytest.raises(RuntimeError, match="not approved"):
            llm_client.LLMClient("openai")
        init.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", list(DEFAULTS))
async def test_settings_connection_denied_before_decryption(provider, monkeypatch):
    from backend.ai import llm_client
    monkeypatch.setattr(llm_client.settings, "PROCURA_APPROVED_MODEL", "")
    config = dict(llm_provider=provider, llm_model="", llm_max_tokens=100, llm_temperature=0.2)
    with patch.object(llm_client, "model_settings", return_value=config), \
         patch.object(settings, "get_api_key") as early, \
         patch.object(llm_client, "get_api_key") as sdk_key:
        result = await settings.test_api_key(provider.upper() + "_API_KEY", {})
        assert result == {"success": False, "error": "Provider unavailable"}
        early.assert_not_called()
        sdk_key.assert_not_called()


@pytest.mark.asyncio
async def test_discovery_test_still_checks_credential_before_use():
    with patch.object(settings, "get_api_key", return_value=None) as read, \
         patch("httpx.AsyncClient") as http:
        assert await settings.test_api_key("NEWS_API_KEY", {}) == {
            "success": False, "error": "API key not configured"}
        read.assert_called_once_with("NEWS_API_KEY")
        http.assert_not_called()
