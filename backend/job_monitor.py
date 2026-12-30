"""Compose monitor. Route the structured stdout stream to the approved operator sink."""
from http.client import HTTPConnection
import json
import time


def probe(address="backend:8001"):
    conn = HTTPConnection(address, timeout=8)
    try:
        conn.request("GET", "/health/jobs")
        response = conn.getresponse()
        jobs = json.loads(response.read(8192))
        if (response.status in (200, 503) and isinstance(jobs, dict) and len(jobs) == 5
                and all(v in ("fresh", "stale") for v in jobs.values())):
            stale = sorted(k for k, v in jobs.items() if v == "stale")
            if (response.status == 503) == bool(stale):
                return tuple(stale)
    except Exception:
        # No provider data or exception contents in operational events.
        pass
    finally:
        conn.close()
    return ("monitor-unavailable",)


def probe_uploads(address="backend:8001"):
    conn = HTTPConnection(address, timeout=10)
    try:
        conn.request("GET", "/health")
        response = conn.getresponse()
        raw = response.read(8193)
        if response.status == 200 and len(raw) <= 8192:
            body = json.loads(raw)
            checks = body["checks"]
            state = checks["uploads"]
            if checks["database"] == "connected":
                if state == "current" and body["status"] in ("healthy", "degraded"):
                    return state
                if body["status"] == "degraded" and state in ("disabled", "stale", "unavailable", "unverified"):
                    return state
    except Exception:
        # Never forward response contents or exception details to the operator sink.
        pass
    finally:
        conn.close()
    return "monitor-unavailable"


class _Transitions:
    def __init__(self):
        self.previous = None
        self.last_report = 0

    def transition(self, state, now, alarm):
        if self.previous == state and (not alarm or now - self.last_report < 900):
            return None
        event = alarm or ("ready" if self.previous is None else "recovered")
        self.previous, self.last_report = state, now
        return event


class Monitor(_Transitions):
    def update(self, stale, now):
        event = self.transition(stale, now, "stale" if stale else None)
        if event:
            return {"component": "procura-scheduler", "event": event, "jobs": list(stale)}


class UploadMonitor(_Transitions):
    def update(self, state, now):
        event = self.transition(state, now, "blocked" if state != "current" else None)
        if event:
            return {"component": "procura-uploads", "event": event, "state": state}


if __name__ == "__main__":
    checks = [(Monitor(), probe), (UploadMonitor(), probe_uploads)]
    while True:
        for monitor, poll in checks:
            report = monitor.update(poll(), time.monotonic())
            if report:
                print(json.dumps(report), flush=True)
        time.sleep(30)
