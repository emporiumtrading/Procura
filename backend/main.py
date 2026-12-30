"""
Procura Backend - Main FastAPI Application
"""
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
import structlog
import uvicorn

from .config import settings as app_settings

# Initialize Sentry when DSN is configured (optional)
if app_settings.SENTRY_DSN:
    import sentry_sdk
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    sentry_sdk.init(
        dsn=app_settings.SENTRY_DSN,
        integrations=[FastApiIntegration()],
        environment=app_settings.ENVIRONMENT,
        traces_sample_rate=0.1,
        profiles_sample_rate=0.1,
        send_default_pii=False,
    )

from .routers import opportunities, submissions, connectors, audit, admin, feeds
from .routers import settings as settings_router
from .routers import documents, follow_ups, correspondence
from .routers import company_profile
from .routers import market_intel

logger = structlog.get_logger()

def _get_limiter_storage() -> str:
    """
    Use Redis for rate limiting when a non-localhost Redis URL is configured,
    otherwise fall back to in-memory. This prevents startup failures on
    deployments (e.g. Render free tier) where Redis is not yet set up.
    """
    url = (app_settings.REDIS_URL or "").strip()
    is_remote = (
        url.startswith("redis://")
        and "localhost" not in url
        and "127.0.0.1" not in url
    ) or url.startswith("rediss://")
    if is_remote:
        return url
    return "memory://"


limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[f"{app_settings.RATE_LIMIT_PER_MINUTE}/minute"],
    storage_uri=_get_limiter_storage(),
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan events - startup and shutdown
    """
    # Startup
    logger.info("Starting Procura API", environment=app_settings.ENVIRONMENT)
    
    logger.info("Discovery mode", scheduled=app_settings.SCHEDULED_DISCOVERY)

    yield
    
    # Shutdown
    logger.info("Shutting down Procura API")


# Create FastAPI application
app = FastAPI(
    title="Procura Ops API",
    description="Government Contract Opportunity Automation Platform",
    version="1.0.0",
    docs_url="/docs" if app_settings.DEBUG else None,
    redoc_url="/redoc" if app_settings.DEBUG else None,
    lifespan=lifespan
)

# Wire rate limiter
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# ===========================================
# MIDDLEWARE
# ===========================================

# CORS - Must be added FIRST to handle preflight requests properly
app.add_middleware(
    CORSMiddleware,
    allow_origins=app_settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Accept",
        "X-Requested-With",
        "X-Client-Info",
    ],
    expose_headers=["*"],
    max_age=3600,  # Cache preflight requests for 1 hour
)


# Handle OPTIONS preflight requests explicitly
@app.middleware("http")
async def handle_preflight(request: Request, call_next):
    """Explicitly handle OPTIONS preflight requests"""
    if request.method == "OPTIONS":
        # Let CORS middleware handle it - just pass through
        response = await call_next(request)
        return response
    return await call_next(request)


# Request logging middleware
@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Log all requests with timing"""
    import time
    start_time = time.time()

    response = await call_next(request)

    process_time = (time.time() - start_time) * 1000
    logger.info(
        "Request completed",
        method=request.method,
        path=request.url.path,
        status_code=response.status_code,
        duration_ms=round(process_time, 2)
    )

    response.headers["X-Process-Time"] = str(round(process_time, 2))
    return response


# ===========================================
# EXCEPTION HANDLERS
# ===========================================

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Handle validation errors with clear messages"""
    errors = []
    for error in exc.errors():
        errors.append({
            "field": ".".join(str(loc) for loc in error["loc"]),
            "message": error["msg"]
        })
    
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={
            "success": False,
            "message": "Validation error",
            "errors": errors
        }
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Catch-all exception handler"""
    logger.error("Unhandled exception", error=str(exc), path=request.url.path)
    
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "success": False,
            "message": "Internal server error" if app_settings.is_production or not app_settings.DEBUG else str(exc)
        }
    )


# ===========================================
# ROUTERS
# ===========================================

app.include_router(
    opportunities.router,
    prefix="/api/opportunities",
    tags=["Opportunities"]
)

app.include_router(
    submissions.router,
    prefix="/api/submissions",
    tags=["Submissions"]
)

app.include_router(
    connectors.router,
    prefix="/api/connectors",
    tags=["Connectors"]
)

app.include_router(
    audit.router,
    prefix="/api/audit-logs",
    tags=["Audit"]
)

app.include_router(
    admin.router,
    prefix="/api/admin",
    tags=["Admin"]
)

app.include_router(
    feeds.router,
    prefix="/api/feeds",
    tags=["Feeds"]
)

app.include_router(
    settings_router.router,
    prefix="/api/settings",
    tags=["Settings"]
)

app.include_router(
    documents.router,
    prefix="/api/documents",
    tags=["Documents"]
)

app.include_router(
    follow_ups.router,
    prefix="/api/follow-ups",
    tags=["Follow-ups"]
)

app.include_router(
    correspondence.router,
    prefix="/api/correspondence",
    tags=["Correspondence"]
)

app.include_router(
    company_profile.router,
    prefix="/api/company-profile",
    tags=["Company Profile"]
)

app.include_router(
    market_intel.router,
    prefix="/api/market-intel",
    tags=["Market Intelligence"]
)


# ===========================================
# ROOT ENDPOINTS
# ===========================================

@app.get("/", tags=["Health"])
async def root():
    """API root - health check"""
    return {
        "name": "Procura Ops API",
        "version": "1.0.0",
        "status": "healthy",
        "environment": app_settings.ENVIRONMENT
    }


@app.get("/live", tags=["Health"])
def live():
    return {"status": "alive"}


@app.get("/api/health", include_in_schema=False)
@app.get("/health", tags=["Health"])
async def health_check():
    import redis
    from .database import get_supabase_client
    from .readiness import readiness
    body, code = await readiness(app_settings, get_supabase_client, redis.from_url)
    return JSONResponse(body, status_code=code)


@app.get("/health/jobs", tags=["Health"])
def job_health():
    if not app_settings.SCHEDULED_DISCOVERY:
        return {"mode": "manual"}
    from .tasks.celery_app import celery_app
    from .readiness import job_freshness
    import redis
    try:
        states = job_freshness(redis.from_url(app_settings.REDIS_URL, socket_timeout=2,
                               socket_connect_timeout=1), celery_app.conf.beat_schedule)
        return JSONResponse(states, status_code=503 if "stale" in states.values() else 200)
    except Exception:
        return JSONResponse({"status": "unavailable"}, status_code=503)


# ===========================================
# MAIN
# ===========================================

if __name__ == "__main__":
    import os
    uvicorn.run(
        "backend.main:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", 8001)),
        reload=app_settings.DEBUG
    )
