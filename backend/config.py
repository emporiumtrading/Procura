"""
Procura Backend Configuration
Loads all environment variables and provides type-safe access
"""
import os
from .model_registry import DEFAULTS
from functools import lru_cache
from typing import Optional
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables"""
    
    # ===========================================
    # Supabase Configuration
    # ===========================================
    SUPABASE_URL: str
    SUPABASE_SERVICE_ROLE_KEY: Optional[str] = None  # Optional for dev (use anon key)
    SUPABASE_ANON_KEY: Optional[str] = None
    
    # ===========================================
    # Redis / Celery Configuration
    # ===========================================
    CLAMD_HOST: Optional[str] = None
    CLAMD_PORT: int = 3310
    CLAMD_MAX_AGE_HOURS: int = Field(default=48, ge=1, le=168)
    SCHEDULED_DISCOVERY: bool = False
    REDIS_URL: str = ""
    CELERY_BROKER_URL: Optional[str] = None  # Falls back to REDIS_URL
    CELERY_RESULT_BACKEND: Optional[str] = None  # Falls back to REDIS_URL
    
    # ===========================================
    # API Keys - Discovery Sources
    # ===========================================
    GOVCON_API_KEY: Optional[str] = None
    SAM_GOV_API_KEY: Optional[str] = None
    GRANTS_GOV_API_KEY: Optional[str] = None
    USASPENDING_API_KEY: Optional[str] = None
    USASPENDING_API_BASE: Optional[str] = "https://api.usaspending.gov/api/v2"
    NEWS_API_KEY: Optional[str] = None
    NEWS_API_BASE: Optional[str] = "https://newsapi.org/v2"
    
    # ===========================================
    # LLM Provider Configuration
    # ===========================================
    PROCURA_LLM_PROVIDER: str = "google"  # anthropic, openai, google
    ANTHROPIC_API_KEY: Optional[str] = None
    OPENAI_API_KEY: Optional[str] = None
    GOOGLE_API_KEY: Optional[str] = None
    
    FREELLMAPI_API_KEY: Optional[str] = Field(None, repr=False, exclude=True)
    PROCURA_FREELLMAPI_SANDBOX: bool = False

    @property
    def gateway_sandbox(self) -> bool:
        return self.PROCURA_FREELLMAPI_SANDBOX and self.ENVIRONMENT in {"test", "development", "staging"}

    # Deployment policy. A database setting or key alone cannot authorize egress.
    PROCURA_APPROVED_MODEL: str = ""

    # LLM Settings
    LLM_MODEL: str = DEFAULTS["google"]
    LLM_MAX_TOKENS: int = 2048
    LLM_TEMPERATURE: float = 0.3
    
    # ===========================================
    # Security Configuration
    # ===========================================
    VAULT_ENCRYPTION_KEY: Optional[str] = None  # 32-byte base64 encoded key for Fernet
    AUDIT_SIGNING_KEY: Optional[str] = None  # HMAC secret for audit log signatures
    JWT_SECRET_KEY: Optional[str] = None  # For local JWT validation
    
    # ===========================================
    # Application Settings
    # ===========================================
    ENVIRONMENT: str = "development"  # development, staging, production
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"
    
    # CORS
    PROCURA_ALLOWED_ORIGINS: str = "http://localhost:5173,http://localhost:3000"
    
    # Rate Limiting
    RATE_LIMIT_PER_MINUTE: int = 100
    
    # Discovery Settings
    DISCOVERY_DEFAULT_INTERVAL_MINUTES: int = 15
    DISCOVERY_MAX_RETRIES: int = 3

    # Error Reporting (optional - no-op when not set)
    SENTRY_DSN: Optional[str] = None

    # ===========================================
    # Computed Properties
    # ===========================================
    
    @property
    def celery_broker(self) -> str:
        return self.CELERY_BROKER_URL or self.REDIS_URL
    
    @property
    def celery_backend(self) -> str:
        return self.CELERY_RESULT_BACKEND or self.REDIS_URL
    
    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.PROCURA_ALLOWED_ORIGINS.split(",")]
    
    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"

    @model_validator(mode="after")
    def require_production_secrets(self) -> "Settings":
        """Fail startup in production if required secrets are missing."""
        if self.ENVIRONMENT == "production" and (
            self.PROCURA_FREELLMAPI_SANDBOX or self.FREELLMAPI_API_KEY
            or self.PROCURA_LLM_PROVIDER == "freellmapi"
            or self.PROCURA_APPROVED_MODEL.startswith("freellmapi/")
        ):
            raise ValueError("FreeLLMAPI sandbox is prohibited in production")
        if self.ENVIRONMENT != "production":
            return self
        missing = []
        if not self.SUPABASE_URL.startswith("https://"):
            missing.append("SUPABASE_URL (HTTPS)")
        if not (self.SUPABASE_ANON_KEY or "").strip():
            missing.append("SUPABASE_ANON_KEY")
        if not (self.SUPABASE_SERVICE_ROLE_KEY or "").strip():
            missing.append("SUPABASE_SERVICE_ROLE_KEY")
        if not (self.VAULT_ENCRYPTION_KEY or "").strip():
            missing.append("VAULT_ENCRYPTION_KEY")
        if not (self.AUDIT_SIGNING_KEY or "").strip():
            missing.append("AUDIT_SIGNING_KEY")
        if self.SCHEDULED_DISCOVERY and not self.REDIS_URL.strip():
            missing.append("REDIS_URL")
        if missing:
            raise ValueError(
                f"Production requires these secrets: {', '.join(missing)}. "
                "Set them in your environment or .env."
            )
        return self

    @property
    def supabase_key(self) -> str:
        """Return service role key if available, otherwise anon key"""
        return self.SUPABASE_SERVICE_ROLE_KEY or self.SUPABASE_ANON_KEY or ""
    
    model_config = SettingsConfigDict(
        env_file=os.path.join(os.path.dirname(__file__), ".env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore"
    )


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance"""
    return Settings()


# Convenience alias
settings = get_settings()

