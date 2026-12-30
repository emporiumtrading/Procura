"""CI only. Disposable localhost Redis and a real Celery worker with synthetic job bodies."""
import json
import os
import uuid
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import AsyncMock, patch

if os.getenv("CI") != "true" or os.getenv("REDIS_URL") != "redis://127.0.0.1:6379/14" or os.getenv("ENVIRONMENT") != "test":
    raise SystemExit("Run in the disposable CI Redis service only")

import redis
from celery.beat import Scheduler
from celery.signals import after_task_publish
from backend.job_monitor import Monitor, probe
from celery.contrib.testing.worker import start_worker
from backend.tasks.celery_app import celery_app
from backend.tasks import discovery, follow_ups
from backend.main import job_health

broker = redis.from_url(os.environ["REDIS_URL"])
schedule = celery_app.conf.beat_schedule
assert len(schedule) == 5 and broker.dbsize() == 0
keys = ["procura:last-good:" + name for name in schedule]


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        assert self.path == "/health/jobs"
        response = job_health()
        self.send_response(response.status_code)
        self.end_headers()
        self.wfile.write(response.body)

    def log_message(self, *args):
        pass


server = HTTPServer(("127.0.0.1", 0), Health)
Thread(target=server.serve_forever, daemon=True).start()
monitor = Monitor()


def poll():
    return monitor.update(probe("127.0.0.1:" + str(server.server_port)), time.monotonic())


beat = Scheduler(app=celery_app, lazy=True)
beat.merge_inplace(schedule)
assert set(beat.schedule) == set(schedule)


def submit():
    # Run Beat's actual due-time selection, publication and rescheduling with synthetic last-run times.
    sent = []

    def capture(headers=None, **kwargs):
        sent.append(headers["id"])

    after_task_publish.connect(capture, weak=False)
    try:
        for name, entry in beat.schedule.items():
            assert entry.schedule.run_every.total_seconds() == schedule[name]["schedule"]
            entry.last_run_at = celery_app.now() - entry.schedule.run_every - timedelta(seconds=1)
        beat.populate_heap()
        for _ in schedule:
            beat.tick()
        assert beat.tick() > 0
        assert len(sent) == len(set(sent)) == 5
        return [celery_app.AsyncResult(task_id) for task_id in sent]
    finally:
        after_task_publish.disconnect(capture)


def settle(results):
    for result in results:
        assert result.get(timeout=20) == {"success": True}
        result.forget()
    for _ in range(50):
        if job_health().status_code == 200:
            return
        time.sleep(.1)
    raise AssertionError("Successful jobs did not clear freshness alarm")


with patch.object(discovery, "_run_discovery", new=AsyncMock(return_value={"success": True})) as feeds, \
     patch.object(follow_ups, "_run_follow_up_checks", new=AsyncMock(return_value={"success": True})) as checks, \
     patch.object(follow_ups, "_sync_all_submissions", new=AsyncMock(return_value={"success": True})) as sync:
    with start_worker(celery_app, perform_ping_check=False, pool="solo"):
        settle(submit())
        assert poll()["event"] == "ready"
    assert (feeds.await_count, checks.await_count, sync.await_count) == (3, 1, 1)
    for key in keys:
        broker.set(key, "1", ex=60)
    pending = submit()
    assert job_health().status_code == 503 and all(not result.ready() for result in pending)
    alarm = poll()
    assert alarm["event"] == "stale" and alarm["jobs"] == sorted(schedule)
    assert poll() is None
    # Independent local receiver. A machine receipt is never human acknowledgment.
    incident = uuid.uuid4().hex
    inbox = "fixture:alarms:" + incident
    receipts = "fixture:receipts:" + incident

    def receive():
        receiver = redis.from_url(os.environ["REDIS_URL"])
        try:
            for phase in ("stale", "recovered"):
                message = receiver.blpop(inbox, timeout=10)
                if not message:
                    return
                payload = json.loads(message[1])
                if payload["id"] != incident or payload["report"]["event"] != phase:
                    return
                receiver.rpush(receipts, incident + ":" + phase)
        finally:
            receiver.close()

    def deliver(report):
        broker.rpush(inbox, json.dumps({"id": incident, "report": report}))
        reply = broker.blpop(receipts, timeout=5)
        assert reply and reply[1].decode() == incident + ":" + report["event"]

    listener = Thread(target=receive, daemon=True)
    listener.start()
    deliver(alarm)
    with start_worker(celery_app, perform_ping_check=False, pool="solo"):
        settle(pending)
    assert (feeds.await_count, checks.await_count, sync.await_count) == (6, 2, 2)
    recovered = poll()
    assert recovered["event"] == "recovered" and poll() is None
    deliver(recovered)
    listener.join(timeout=2)
    assert not listener.is_alive() and not broker.exists(inbox, receipts)
    print("PASS isolated receiver acknowledged one stale event and one recovery, no human notification")
    assert broker.llen("celery") == 0
    assert sorted(call.args[0] for call in feeds.await_args_list) == sorted(["govcon", "sam", "usaspending"] * 2)
    print("PASS Beat emitted five jobs per cycle, worker stop, stale alarm, recovery, no duplicate calls")
    beat.close()
    server.shutdown()
    server.server_close()
