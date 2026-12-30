"""
LLM Client
Provider-swappable LLM client supporting direct providers and an isolated FreeLLMAPI sandbox.
Resolves API keys dynamically from the Settings UI (DB) with env-var fallback.
"""
import asyncio
import json
from typing import Optional, Dict, Any
import structlog

from ..config import settings
from ..api_keys import get_api_key
from ..model_registry import resolve_model

logger = structlog.get_logger()


def approved_model(provider: str, model: str) -> bool:
    """Only the exact resolved provider and model may send requests."""
    from ..model_registry import DEFAULTS
    if provider == "freellmapi" and not settings.gateway_sandbox:
        return False
    return (provider in DEFAULTS and DEFAULTS[provider] == model
            and settings.PROCURA_APPROVED_MODEL == f"{provider}/{model}")


def model_settings():
    """Take one settings snapshot. A failed read must not switch providers."""
    from ..database import get_supabase_client
    keys = ["llm_provider", "llm_model", "llm_temperature", "llm_max_tokens"]
    rows = get_supabase_client().table("system_settings").select("key,value").in_("key", keys).execute()
    overrides = {row["key"]: row["value"] for row in rows.data}
    provider = overrides.get("llm_provider", settings.PROCURA_LLM_PROVIDER)
    if isinstance(provider, dict):
        # The original bootstrap stores a legacy routing object instead of a provider name.
        provider = settings.PROCURA_LLM_PROVIDER
    return {
        "llm_provider": provider,
        "llm_model": overrides.get("llm_model", settings.LLM_MODEL),
        "llm_temperature": float(overrides.get("llm_temperature", settings.LLM_TEMPERATURE)),
        "llm_max_tokens": int(overrides.get("llm_max_tokens", settings.LLM_MAX_TOKENS)),
    }


class LLMClient:
    """Use one provider and model for an entire generation operation."""

    def __init__(self, provider: Optional[str] = None):
        config = model_settings()
        self.provider = provider or config["llm_provider"]
        self.model = resolve_model(self.provider, config["llm_model"])
        if not approved_model(self.provider, self.model):
            raise RuntimeError("Model not approved for this deployment")
        self.temperature = config["llm_temperature"]
        self.max_tokens = config["llm_max_tokens"]
        self._client = None
        logger.info("Model selected", provider=self.provider, model=self.model)
        self._init_client()

    def _init_client(self):
        """Initialize the appropriate LLM client using dynamic API keys."""
        if self.provider == "freellmapi":
            self._client = get_api_key("FREELLMAPI_API_KEY")
        elif self.provider == "anthropic":
            try:
                import anthropic
                api_key = get_api_key("ANTHROPIC_API_KEY")
                if not api_key:
                    logger.warning("Anthropic API key not configured")
                    return
                self._client = anthropic.Anthropic(api_key=api_key, timeout=20, max_retries=0)
            except ImportError:
                logger.warning("Anthropic package not installed")

        elif self.provider == "openai":
            try:
                import openai
                api_key = get_api_key("OPENAI_API_KEY")
                if not api_key:
                    logger.warning("OpenAI API key not configured")
                    return
                self._client = openai.OpenAI(api_key=api_key, timeout=20, max_retries=0)
            except ImportError:
                logger.warning("OpenAI package not installed")

        elif self.provider == "google":
            try:
                api_key = get_api_key("GOOGLE_API_KEY")
                if not api_key:
                    logger.warning("Google/Gemini API key not configured")
                    return

                from google import genai
                from google.genai import types
                self._client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=20000))
                logger.info("Gemini client initialized", model=self.model)
            except Exception as e:
                logger.warning("Gemini initialization failed", kind=type(e).__name__)

    async def complete(self, prompt: str, max_tokens: int = None) -> str:
        # Provider clients are synchronous. Keep the API event loop available for health checks.
        return await asyncio.to_thread(self._complete, prompt, max_tokens)

    def _complete(self, prompt, max_tokens):
        max_tokens = max_tokens or self.max_tokens

        try:
            if self.provider == "freellmapi" and self._client:
                from .freellmapi import complete
                if not approved_model(self.provider, self.model):
                    raise ValueError("Sandbox disabled")
                return complete(self._client, prompt, max_tokens, self.temperature)

            if self.provider == "anthropic" and self._client:
                response = self._client.messages.create(
                    model=self.model,
                    max_tokens=max_tokens,
                    messages=[{"role": "user", "content": prompt}]
                )
                if response.stop_reason != "end_turn":
                    raise ValueError("Incomplete generation")
                return response.content[0].text

            elif self.provider == "openai" and self._client:
                response = self._client.chat.completions.create(
                    model=self.model,
                    max_tokens=max_tokens,
                    messages=[{"role": "user", "content": prompt}]
                )
                if response.choices[0].finish_reason != "stop":
                    raise ValueError("Incomplete generation")
                return response.choices[0].message.content

            elif self.provider == "google" and self._client:
                from google.genai import types
                response = self._client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        maxOutputTokens=max_tokens,
                        temperature=self.temperature,
                    ),
                )
                if not response.candidates or response.candidates[0].finish_reason != types.FinishReason.STOP:
                    raise ValueError("Incomplete generation")
                return response.text or ""
            else:
                raise ValueError(f"LLM provider '{self.provider}' not configured")

        except Exception as e:
            logger.error("LLM completion failed", provider=self.provider, kind=type(e).__name__)
            raise RuntimeError("AI service unavailable") from None

    async def analyze_json(self, prompt: str, schema: Optional[Dict] = None) -> Dict[str, Any]:
        """Generate structured JSON response"""
        full_prompt = prompt
        if schema:
            full_prompt += f"\n\nRespond with valid JSON matching this schema:\n{json.dumps(schema, indent=2)}"
        else:
            full_prompt += "\n\nRespond with valid JSON only."

        response = await self.complete(full_prompt)

        # Extract JSON from response
        try:
            if "```json" in response:
                response = response.split("```json")[1].split("```")[0]
            elif "```" in response:
                response = response.split("```")[1].split("```")[0]

            return json.loads(response.strip())
        except json.JSONDecodeError as e:
            logger.error("Failed to parse LLM JSON response", kind=type(e).__name__)
            raise ValueError("LLM did not return valid JSON")


def get_llm_client(provider: Optional[str] = None) -> LLMClient:
    """Get an LLM client with the latest settings."""
    return LLMClient(provider=provider)


async def check_structured_connection(provider: Optional[str] = None) -> dict:
    """Require an exact structured response and never echo model output or provider errors."""
    try:
        client = get_llm_client(provider)
        result = await client.analyze_json('Respond with exactly {"ready":true}')
        if not isinstance(result, dict) or set(result) != {"ready"} or result["ready"] is not True:
            return {"success": False, "error": "Model response failed validation"}
        return {"success": True, "provider": client.provider, "model": client.model,
                "message": "Structured model response verified"}
    except Exception as exc:
        logger.warning("Model check unavailable", kind=type(exc).__name__)
        return {"success": False, "error": "Provider unavailable"}
