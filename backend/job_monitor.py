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


class Monitor:
    def __init__(self):
        self.previous = None
        self.last_report = 0

    def update(self, stale, now):
        changed = self.previous != stale
        if not changed and (not stale or now - self.last_report < 900):
            return None
        event = "stale" if stale else ("ready" if self.previous is None else "recovered")
        self.previous, self.last_report = stale, now
        return {"component": "procura-scheduler", "event": event, "jobs": list(stale)}


if __name__ == "__main__":
    monitor = Monitor()
    while True:
        report = monitor.update(probe(), time.monotonic())
        if report:
            print(json.dumps(report), flush=True)
        time.sleep(30)
