"""
Dynamic API Key Resolution
Checks database (system_settings) first, falls back to environment variables.
API keys stored in DB are encrypted via the Fernet vault.
"""
from typing import Optional
import os
import structlog

from .config import settings

logger = structlog.get_logger()

# Keys that can be managed via the Settings UI
MANAGED_KEYS = {
    "GOVCON_API_KEY": {
        "label": "GovCon API",
        "category": "discovery",
        "description": "Aggregated federal contract opportunities",
        "test_url": None,
    },
    "SAM_GOV_API_KEY": {
        "label": "SAM.gov",
        "category": "discovery",
        "description": "Federal government procurement portal",
        "test_url": None,
    },
    "NEWS_API_KEY": {
        "label": "NewsAPI",
        "category": "discovery",
        "description": "Market intelligence news feed",
        "test_url": None,
    },
    "ANTHROPIC_API_KEY": {
        "label": "Anthropic (Claude)",
        "category": "ai",
        "description": "Optional model provider. Requires the Anthropic SDK.",
        "test_url": None,
    },
    "OPENAI_API_KEY": {
        "label": "OpenAI (GPT-4)",
        "category": "ai",
        "description": "Optional model provider. Requires the OpenAI SDK.",
        "test_url": None,
    },
    "FREELLMAPI_API_KEY": {
        "label": "FreeLLMAPI (synthetic sandbox)",
        "category": "ai",
        "description": "Dedicated local gateway token only. Never use a downstream provider key.",
        "test_url": None,
    },
    "GOOGLE_API_KEY": {
        "label": "Google (Gemini)",
        "category": "ai",
        "description": "Default model provider for the pilot build.",
        "test_url": None,
    },
}

def _is_placeholder(value: Optional[str]) -> bool:
    if not value:
        return True
    v = value.strip()
    if not v:
        return True
    upper = v.upper()
    return upper == "PLACEHOLDER" or "PLACEHOLDER" in upper or v.startswith("your-")


def _stored_keys(names):
    """Read one snapshot for this operation. Empty rows and failed reads are distinct."""
    from .database import get_supabase_client
    keys = [f"api_key.{name}" for name in names]
    try:
        rows = (get_supabase_client().table("system_settings").select("key,value")
                .in_("key", keys).execute().data)
        if not isinstance(rows, list):
            raise ValueError("Missing key records")
        values = {}
        for row in rows:
            if row["key"] not in keys or row["key"] in values:
                raise ValueError("Unexpected key record")
            values[row["key"]] = row["value"]
        return values
    except Exception as exc:
        logger.warning("Key store unavailable", kind=type(exc).__name__)
        return None


def _resolve(name, rows):
    """Only a confirmed absent override permits the configured environment fallback."""
    if name == "FREELLMAPI_API_KEY" and not settings.gateway_sandbox:
        return None, "unavailable"
    if rows is None:
        return None, "unavailable"
    key = f"api_key.{name}"
    if key in rows:
        from .security.vault import decrypt_credentials
        try:
            value = decrypt_credentials(rows[key])["value"]
            if not isinstance(value, str) or _is_placeholder(value):
                raise ValueError("Invalid stored credential")
            return value, "database"
        except Exception:
            logger.warning("Stored key unavailable", key=name)
            return None, "unavailable"
    value = getattr(settings, name, None)
    if name == "GOOGLE_API_KEY" and _is_placeholder(value):
        value = os.getenv("GEMINI_API_KEY")
    return (None, None) if _is_placeholder(value) else (value, "environment")


def get_api_key(key_name: str) -> Optional[str]:
    if key_name not in MANAGED_KEYS:
        return None
    return _resolve(key_name, _stored_keys([key_name]))[0]


def key_statuses() -> dict:
    """Fetch settings once. Neither raw values nor key fragments leave the service."""
    rows = _stored_keys(MANAGED_KEYS)
    if rows is None:
        raise RuntimeError("Key store unavailable")
    statuses = {}
    for name in MANAGED_KEYS:
        value, source = _resolve(name, rows)
        statuses[name] = {"configured": bool(value), "source": source, "preview": None}
    return statuses


def store_api_key(key_name: str, value: str, user_id: Optional[str] = None) -> bool:
    """Encrypt and store an API key in system_settings."""
    from .database import get_supabase_client
    from .security.vault import encrypt_credentials
    from datetime import datetime, timezone

    try:
        if key_name not in MANAGED_KEYS or _is_placeholder(value):
            return False
        encrypted = encrypt_credentials({"value": value})
        client = get_supabase_client()
        result = client.table("system_settings").upsert({
            "key": f"api_key.{key_name}",
            "value": encrypted,
            "updated_by": user_id,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }).execute()

        row, = result.data
        return row["key"] == f"api_key.{key_name}" and row["value"] == encrypted
    except Exception as exc:
        logger.error("Failed to store API key", key=key_name, kind=type(exc).__name__)
        return False


def delete_api_key(key_name: str) -> bool:
    """Confirm removal of a stored override. An environment value may still exist."""
    from .database import get_supabase_client
    if key_name not in MANAGED_KEYS:
        return False
    try:
        key = f"api_key.{key_name}"
        result = get_supabase_client().table("system_settings").delete().eq("key", key).execute()
        row, = result.data
        return row["key"] == key
    except Exception as exc:
        logger.error("Failed to delete API key", key=key_name, kind=type(exc).__name__)
        return False
