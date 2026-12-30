"""Readiness checks use short deadlines and never include connection details."""
import asyncio
import time


async def readiness(settings, get_db, redis_factory):
    checks = {}
    required = True

    def probe_db():
        return get_db().table("submissions").select("id,package_version").limit(1).execute()

    async def probe(name, fn):
        try:
            await asyncio.wait_for(asyncio.to_thread(fn), timeout=3)
            checks[name] = "connected"
            return True
        except Exception:
            checks[name] = "unavailable"
            return False

    required = await probe("database", probe_db)
    url = (settings.REDIS_URL or "").strip()
    if url:
        def ping():
            redis_factory(url, socket_connect_timeout=1, socket_timeout=1).ping()
        available = await probe("redis", ping)
        if settings.SCHEDULED_DISCOVERY or settings.is_production:
            required &= available
    else:
        checks["redis"] = "unavailable" if settings.SCHEDULED_DISCOVERY else "optional"
        required &= not settings.SCHEDULED_DISCOVERY
    checks["discovery"] = "scheduled" if settings.SCHEDULED_DISCOVERY else "manual"
    checks["uploads"] = "scanner configured" if settings.CLAMD_HOST else "disabled"
    body = {"status": "healthy" if required and "unavailable" not in checks.values() else "degraded",
            "checks": checks, "environment": settings.ENVIRONMENT}
    return body, 200 if required else 503


def job_freshness(redis, schedule):
    now = time.time()
    states = {}
    for name, spec in schedule.items():
        stamp = redis.get("procura:last-good:" + name)
        age = now - float(stamp) if stamp else None
        states[name] = "fresh" if age is not None and 0 <= age <= spec["schedule"] * 2 + 600 else "stale"
    return states
