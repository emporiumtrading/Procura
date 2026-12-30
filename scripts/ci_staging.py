"""Bounded, synthetic, runner-local staging load. No configurable traffic target."""
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from threading import Barrier
import time

import httpx


def exercise_load(work, tls, users, sid):
    if (os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"
            or os.getenv("ENVIRONMENT") != "staging" or os.getenv("SUPABASE_URL") != "http://127.0.0.1:54321"):
        raise RuntimeError("Private CI fixture required")
    origin = "https://localhost:8443"
    revision = os.environ["PROCURA_REVISION"]
    roles = {"admin": "admin", "officer": "contract_officer", "viewer": "viewer"}
    for name in roles:
        if users[name]["email"] != name + "@example.com":
            raise RuntimeError("Synthetic accounts required")

    with httpx.Client(base_url=origin, verify=tls, trust_env=False, timeout=10) as client:
        page = client.get("/release.json").raise_for_status().json()
        api = client.get("/api/health").raise_for_status().json()
        assert page["revision"] == api["revision"] == revision
        assert api["status"] == "healthy" and api["environment"] == "staging"
        assert api["checks"]["uploads"] == "current"
        scenarios = [
            ("admin", "admin/users/me", 200), ("officer", "admin/users/me", 200),
            ("viewer", "admin/users/me", 200), ("viewer", "audit-logs", 403),
            ("officer", "submissions", 200), ("admin", "opportunities", 200),
        ]
        barrier = Barrier(len(scenarios), timeout=15)

        def read(scenario):
            name, path, status = scenario
            headers = {"Authorization": "Bearer " + users[name]["token"]}
            barrier.wait()
            before = time.monotonic()
            result = client.get("/api/" + path, headers=headers)
            elapsed = (time.monotonic() - before) * 1000
            if result.status_code != status or not result.headers.get("content-type", "").startswith("application/json"):
                raise AssertionError(("Unexpected staging response", name, path, result.status_code))
            if status == 200:
                data = result.json()["data"]
                if path == "admin/users/me":
                    assert data["id"] == users[name]["id"] and data["role"] == roles[name]
                elif path == "submissions":
                    assert len(data) == 1 and data[0]["id"] == sid
                else:
                    assert len(data) == 1 and data[0]["external_ref"] == "SYN-001"
            return elapsed

        timings = []
        started = time.monotonic()
        # One synchronized batch every two seconds. No retries or backlog if a batch is slow.
        with ThreadPoolExecutor(max_workers=len(scenarios)) as pool:
            for _ in range(60):
                batch = time.monotonic()
                timings.extend(pool.map(read, scenarios))
                time.sleep(max(0, 2 - (time.monotonic() - batch)))
        elapsed = time.monotonic() - started
    assert len(timings) == 360 and elapsed >= 119
    timings.sort()
    report = {
        "revision": revision, "synthetic": True, "environment": "staging",
        "seconds": round(elapsed, 2), "concurrency": len(scenarios),
        "requests": len(timings), "successful_reads": 300, "expected_denials": 60,
        "unexpected_responses": 0,
        "latency_ms": {f"p{q}": round(timings[math.ceil(q * len(timings) / 100) - 1], 2)
                       for q in (50, 95, 99, 100)},
    }
    (work / "evidence" / "staging-load.json").write_text(json.dumps(report, indent=2) + "\n")
    print("PASS private staging load", json.dumps(report), flush=True)
