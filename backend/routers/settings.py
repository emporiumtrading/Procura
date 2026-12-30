"""
Settings Router
API key management and system configuration
"""
from typing import Optional, Dict, Any
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
import structlog

from ..dependencies import require_role
from ..api_keys import (
    MANAGED_KEYS,
    get_api_key,
    key_statuses,
    store_api_key,
    delete_api_key,
)
from ..config import settings
from ..model_registry import DEFAULTS, resolve_model

logger = structlog.get_logger()


def _allowed_key(name):
    return name in MANAGED_KEYS and (name != "FREELLMAPI_API_KEY" or settings.gateway_sandbox)

router = APIRouter(tags=["Settings"])


# ============================================
# Request / Response Models
# ============================================

class APIKeyUpdate(BaseModel):
    value: str


class APIKeyBulkUpdate(BaseModel):
    keys: Dict[str, str]  # {"ANTHROPIC_API_KEY": "sk-...", ...}


class GeneralSettingsUpdate(BaseModel):
    llm_provider: Optional[str] = None
    llm_model: Optional[str] = None
    llm_temperature: Optional[float] = Field(None, ge=0, le=1)
    llm_max_tokens: Optional[int] = Field(None, ge=256, le=8192)


# ============================================
# API Key Management
# ============================================

@router.get("/api-keys")
async def list_api_keys(
    user: dict = Depends(require_role(["admin"]))
):
    """List all managed API keys with their configuration status."""
    try:
        statuses = key_statuses()
    except RuntimeError:
        raise HTTPException(503, "Credential status unavailable") from None
    return {"keys": {name: {**meta, **statuses[name]} for name, meta in MANAGED_KEYS.items() if _allowed_key(name)}}


@router.put("/api-keys/{key_name}")
async def update_api_key(
    key_name: str,
    body: APIKeyUpdate,
    user: dict = Depends(require_role(["admin"]))
):
    """Store or update a single API key (encrypted in vault)."""
    if not _allowed_key(key_name):
        raise HTTPException(status_code=400, detail=f"Unknown API key: {key_name}")

    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=400, detail="API key value cannot be empty")

    success = store_api_key(key_name, value, user_id=user.get("id"))
    if not success:
        raise HTTPException(status_code=500, detail="Failed to store API key")

    logger.info("API key updated", key=key_name, by=user.get("email"))
    return {
        "success": True,
        "key": key_name,
        "preview": None,
    }


@router.put("/api-keys")
async def bulk_update_api_keys(
    body: APIKeyBulkUpdate,
    user: dict = Depends(require_role(["admin"]))
):
    """Store or update multiple API keys at once."""
    results = {}
    for key_name, value in body.keys.items():
        if not _allowed_key(key_name):
            results[key_name] = {"success": False, "error": "Unknown key"}
            continue
        value = value.strip()
        if not value:
            results[key_name] = {"success": False, "error": "Empty value"}
            continue
        success = store_api_key(key_name, value, user_id=user.get("id"))
        results[key_name] = {"success": success}

    logger.info("API keys bulk updated", keys=list(body.keys.keys()), by=user.get("email"))
    return {"results": results}


@router.delete("/api-keys/{key_name}")
async def remove_api_key(
    key_name: str,
    user: dict = Depends(require_role(["admin"]))
):
    """Remove a stored API key (falls back to env var if available)."""
    if not _allowed_key(key_name):
        raise HTTPException(status_code=400, detail=f"Unknown API key: {key_name}")

    success = delete_api_key(key_name)
    if not success:
        raise HTTPException(503, "Removal unconfirmed. Refresh the credential list.")
    logger.info("API key removed", key=key_name, by=user.get("email"))
    return {"success": success, "key": key_name}


@router.post("/api-keys/{key_name}/test")
async def test_api_key(
    key_name: str,
    user: dict = Depends(require_role(["admin"]))
):
    """Test connectivity for a specific API key."""
    if key_name == "FREELLMAPI_API_KEY" and not settings.gateway_sandbox:
        return {"success": False, "error": "Provider unavailable"}
    if not _allowed_key(key_name):
        raise HTTPException(status_code=400, detail=f"Unknown API key: {key_name}")

    try:
        # The model client checks the deployment policy before it reads a key.
        # A preliminary lookup here would decrypt a disabled provider and race rotation.
        if MANAGED_KEYS[key_name]["category"] == "ai":
            from ..ai.llm_client import check_structured_connection
            return await check_structured_connection(key_name.split("_")[0].lower())

        resolved = get_api_key(key_name)
        if not resolved:
            return {"success": False, "error": "API key not configured"}

        if key_name == "GOVCON_API_KEY":
            import httpx
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(
                    "https://api.govcon.com/v1/opportunities",
                    headers={"Authorization": f"Bearer {resolved}"},
                    params={"limit": 1},
                )
                return {
                    "success": resp.status_code == 200,
                    "status_code": resp.status_code,
                    "message": "Reachable" if resp.status_code == 200 else f"HTTP {resp.status_code}",
                }

        elif key_name == "SAM_GOV_API_KEY":
            import httpx
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(
                    "https://api.sam.gov/opportunities/v2/search",
                    params={"api_key": resolved, "limit": 1, "postedFrom": "01/01/2025", "postedTo": "01/02/2025"},
                )
                return {
                    "success": resp.status_code == 200,
                    "status_code": resp.status_code,
                    "message": "Connected" if resp.status_code == 200 else f"HTTP {resp.status_code}",
                }

        elif key_name == "NEWS_API_KEY":
            import httpx
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(
                    "https://newsapi.org/v2/everything",
                    params={"apiKey": resolved, "q": "test", "pageSize": 1},
                )
                return {
                    "success": resp.status_code == 200,
                    "status_code": resp.status_code,
                    "message": "Connected" if resp.status_code == 200 else f"HTTP {resp.status_code}",
                }


        return {"success": False, "error": "No test available for this key"}

    except Exception as e:
        return {"success": False, "error": "Provider unavailable"}


# ============================================
# General Settings
# ============================================

@router.get("/general")
async def get_general_settings(
    user: dict = Depends(require_role(["admin"]))
):
    from ..ai.llm_client import model_settings
    try:
        config = model_settings()
    except Exception:
        raise HTTPException(503, "Model settings unavailable") from None
    try:
        config["llm_model"] = resolve_model(config["llm_provider"], config["llm_model"])
    except ValueError:
        config["llm_model"] = "unavailable"
    return {**config, "environment": settings.ENVIRONMENT, "debug": settings.DEBUG,
            "freellmapi_sandbox": settings.gateway_sandbox}


@router.put("/general")
async def update_general_settings(
    body: GeneralSettingsUpdate,
    user: dict = Depends(require_role(["admin"]))
):
    """Update general platform settings."""
    from ..database import get_supabase_client

    if body.llm_provider is not None or body.llm_model is not None:
        provider = body.llm_provider
        if provider is None:
            provider = (await get_general_settings(user))["llm_provider"]
        if provider not in DEFAULTS or (provider == "freellmapi" and not settings.gateway_sandbox):
            raise HTTPException(422, "Unsupported provider")
        try:
            # Legacy aliases remain readable, but new writes must explicitly match.
            if (body.llm_model or "").strip() not in ("", DEFAULTS[provider]):
                raise ValueError("Choose the registered model for this provider or leave it blank.")
            body.llm_model = resolve_model(provider, body.llm_model)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        body.llm_provider = provider

    updated = body.model_dump(exclude_none=True)
    if not updated:
        raise HTTPException(422, "No settings supplied")
    timestamp = datetime.now(timezone.utc).isoformat()
    rows = [{"key": key, "value": value, "updated_at": timestamp, "updated_by": user["id"]}
            for key, value in updated.items()]
    try:
        # One PostgREST statement keeps provider, model and sampling parameters together.
        result = get_supabase_client().table("system_settings").upsert(rows, on_conflict="key").execute()
        if {row["key"]: row["value"] for row in result.data} != updated:
            raise ValueError("Incomplete response")
    except Exception:
        raise HTTPException(503, "Settings save unconfirmed. Reload before retrying.") from None
    logger.info("General settings updated", keys=list(updated.keys()), by=user["id"])
    return {"success": True, "updated": updated}


@router.post("/reload")
async def reload_settings(
    user: dict = Depends(require_role(["admin"]))
):
    """Compatibility endpoint. Every operation now reads the current settings."""
    await list_api_keys(user)
    return {"success": True, "message": "Credential status refreshed"}


# ============================================
# Automation Health
# ============================================

@router.get("/automation/status")
async def automation_status(
    user: dict = Depends(require_role(["admin"]))
):
    return {"ready": False, "manual_handoff": True}
