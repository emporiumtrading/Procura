"""
Celery Configuration
Distributed task queue for scheduled jobs
"""
from celery import Celery
from ..config import settings

celery_app = Celery(
    "procura",
    broker=settings.celery_broker,
    backend=settings.celery_backend,
    include=["backend.tasks.discovery", "backend.tasks.follow_ups"]
)

# Configuration
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=600,  # 10 minute timeout
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
)

# Beat schedule for periodic tasks
celery_app.conf.beat_schedule = {
    "discovery-govcon-every-15min": {
        "task": "backend.tasks.discovery.run_discovery_task",
        "schedule": 900.0,  # 15 minutes
        "args": ["govcon"],
    },
    "discovery-sam-hourly": {
        "task": "backend.tasks.discovery.run_discovery_task",
        "schedule": 3600.0,  # 1 hour
        "args": ["sam"],
    },
    "discovery-usaspending-every-30min": {
        "task": "backend.tasks.discovery.run_discovery_task",
        "schedule": 1800.0,  # 30 minutes
        "args": ["usaspending"],
    },
    "follow-up-checks-every-hour": {
        "task": "backend.tasks.follow_ups.run_follow_up_checks",
        "schedule": 3600.0,  # 1 hour
    },
    "opportunity-sync-daily": {
        "task": "backend.tasks.follow_ups.sync_all_submission_opportunities",
        "schedule": 86400.0,  # 24 hours
    },
}

# Record completed, non-partial jobs. A separate endpoint can be monitored without
# preventing operator access when a scheduled source is down.
from celery.signals import task_postrun


@task_postrun.connect
def record_job(sender=None, args=None, state=None, retval=None, **kwargs):
    if state != "SUCCESS" or not isinstance(retval, dict) or retval.get("success") is not True:
        return
    import time
    import redis
    for key, job in celery_app.conf.beat_schedule.items():
        if sender.name == job["task"] and list(args or []) == job.get("args", []):
            redis.from_url(settings.REDIS_URL, socket_timeout=2).set(
                "procura:last-good:" + key, str(time.time()), ex=int(job["schedule"] * 2 + 600)
            )
