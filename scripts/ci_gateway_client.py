"""Pipe into the packaged API container sharing the gateway's isolated network."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import socket
from threading import Thread
import time
from unittest.mock import patch

from backend.ai import llm_client, proposal_generator, qualification
from backend.routers.settings import test_api_key as test_key
from backend.model_registry import DEFAULTS

assert os.listdir('/sys/class/net') == ['lo']
model = DEFAULTS["freellmapi"]
requests = []
sections = proposal_generator.SECTION_NAMES


class SyntheticModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/v1/chat/completions"
        assert payload["model"] == model
        assert os.environ["FREELLMAPI_API_KEY"] not in str(self.headers) + str(payload)
        prompt = payload["messages"][-1]["content"]
        if '"ready":true' in prompt:
            answer = '{"ready":true}'
        elif "fit_score" in prompt:
            answer = '{"fit_score":81,"effort_score":29,"urgency_score":15}'
        else:
            section, = [key for key in sections if key.replace("_", " ").title() in prompt]
            answer = "Synthetic " + section
        requests.append(answer)
        body = json.dumps({
            "id": "chatcmpl-fixture", "object": "chat.completion", "created": int(time.time()),
            "model": model, "choices": [{"index": 0, "finish_reason": "stop",
            "message": {"role": "assistant", "content": answer}}],
            "usage": {"prompt_tokens": 25, "completion_tokens": 12, "total_tokens": 37},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


async def verify():
    config = {"llm_provider": "freellmapi", "llm_model": model,
              "llm_temperature": 0.2, "llm_max_tokens": 1024}
    # External dependencies are absent in this network. Use the real env credential
    # resolver with a confirmed empty vault and a synthetic settings snapshot.
    with patch.object(llm_client, "model_settings", return_value=config), \
         patch("backend.api_keys._stored_keys", return_value={}), \
         patch("backend.routers.company_profile.get_company_profile", return_value={}), \
         patch.object(qualification, "get_supabase_client", return_value=None):
        key = "FREELLMAPI_API_KEY"
        with patch.object(llm_client.settings, key, "invalid-synthetic-token"):
            assert not (await test_key(key, {}))["success"] and not requests
        ready = await test_key(key, {})
        assert ready["success"] and ready["model"] == model and len(requests) == 1
        print("PASS FreeLLMAPI rejected wrong token and confirmed dedicated route", flush=True)
        notice = {"title": "Synthetic inventory check", "agency": "Fixture"}
        scores = await qualification.qualify_opportunity(notice, force_refresh=True)
        assert scores["fit_score"] == 81
        result = await proposal_generator.generate_full_proposal(notice, {})
        assert all(result[k]["content"] == "Synthetic " + k for k in sections)
        assert len(requests) == 7
        print("PASS FreeLLMAPI scored synthetic notice and generated five sections in isolation")


for attempt in range(50):
    try:
        with socket.create_connection(("127.0.0.1", 3001), timeout=1):
            break
    except OSError:
        time.sleep(0.2)
else:
    raise SystemExit("Sandbox listener unavailable")
with ThreadingHTTPServer(("127.0.0.1", 3101), SyntheticModel) as server:
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        asyncio.run(verify())
    finally:
        server.shutdown()
