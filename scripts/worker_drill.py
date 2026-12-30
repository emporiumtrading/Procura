"""CI only. Disposable localhost Redis and a real Celery worker with synthetic job bodies."""
import os
import time
from unittest.mock import AsyncMock, patch

if os.getenv("CI") != "true" or os.getenv("REDIS_URL") != "redis://127.0.0.1:6379/14" or os.getenv("ENVIRONMENT") != "test":
    raise SystemExit("Run in the disposable CI Redis service only")

import redis
from celery.contrib.testing.worker import start_worker
from backend.tasks.celery_app import celery_app
from backend.tasks import discovery, follow_ups
from backend.main import job_health

broker = redis.from_url(os.environ["REDIS_URL"])
schedule = celery_app.conf.beat_schedule
assert len(schedule) == 5 and broker.dbsize() == 0
keys = ["procura:last-good:" + name for name in schedule]


def submit():
    return [celery_app.tasks[spec["task"]].apply_async(args=spec.get("args", [])) for spec in schedule.values()]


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
    assert (feeds.await_count, checks.await_count, sync.await_count) == (3, 1, 1)
    for key in keys:
        broker.set(key, "1", ex=60)
    pending = submit()
    assert job_health().status_code == 503 and all(not result.ready() for result in pending)
    with start_worker(celery_app, perform_ping_check=False, pool="solo"):
        settle(pending)
    assert (feeds.await_count, checks.await_count, sync.await_count) == (6, 2, 2)
    print("PASS five scheduled messages, stopped worker, simulated stale clock, recovery and call counts")
