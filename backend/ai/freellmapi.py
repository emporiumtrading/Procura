"""Non-production adapter for a dedicated Procura FreeLLMAPI instance."""
import json

import httpx

from ..model_registry import DEFAULTS

# An operator must isolate the gateway and its single custom upstream together.
# Neither settings requests nor database rows can change the destination.
ENDPOINT = "http://127.0.0.1:3001/v1/chat/completions"
MODEL = DEFAULTS["freellmapi"]
MAX_BYTES = 256 * 1024


def complete(token: str, prompt: str, max_tokens: int, temperature: float) -> str:
    if not token or not token.strip() or not 1 <= max_tokens <= 8192 or not 0 <= temperature <= 1:
        raise ValueError("Invalid gateway configuration")
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"}
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=20) as client:
        with client.stream("POST", ENDPOINT, headers=headers, json=payload) as response:
            if (response.status_code != 200
                    or response.headers.get("x-routed-via") != f"custom/{MODEL}"
                    or response.headers.get("content-type", "").split(";")[0].strip() != "application/json"
                    or response.headers.get("content-encoding", "identity") != "identity"):
                raise ValueError("Unexpected gateway response")
            raw = bytearray()
            for chunk in response.iter_bytes():
                if len(raw) + len(chunk) > MAX_BYTES:
                    raise ValueError("Oversized gateway response")
                raw.extend(chunk)
    body = json.loads(raw)
    if body.get("model") != MODEL or "error" in body:
        raise ValueError("Unconfirmed model")
    choice, = body["choices"]
    message = choice["message"]
    text = message.get("content")
    if (choice.get("finish_reason") != "stop" or message.get("role") != "assistant"
            or message.get("tool_calls") or message.get("function_call") or message.get("refusal")
            or not isinstance(text, str) or not text.strip()):
        raise ValueError("Incomplete gateway response")
    return text
