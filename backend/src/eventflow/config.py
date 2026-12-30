from functools import lru_cache
import os
from urllib.parse import urlsplit
from sqlalchemy import make_url
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)
    database_url: str = "sqlite:///./eventflow.db"
    app_env: str = "local"
    allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000,http://127.0.0.1:8000"
    cookie_secure: bool = False
    worker_enabled: bool = True
    worker_poll_seconds: float = Field(default=0.8, ge=0.2, le=10)
    lease_seconds: int = Field(default=30, ge=5, le=600)
    session_hours: int = Field(default=24, ge=1, le=168)
    max_workspaces: int = Field(default=25, ge=1)
    max_workflows: int = Field(default=20, ge=1)
    daily_run_limit: int = Field(default=100, ge=1)
    global_daily_run_limit: int = Field(default=0, ge=0)
    max_event_bytes: int = Field(default=65536, ge=1024, le=65536)
    max_graph_bytes: int = Field(default=65536, ge=1024, le=65536)
    run_retention_days: int = Field(default=0, ge=0, le=365)
    database_schema: str = "eventflow"
    max_body_bytes: int = Field(default=131072, ge=1024, le=1048576)
    static_dir: str = ""
    @property
    def origins(self) -> list[str]:
        origins=[v.strip().rstrip("/") for v in self.allowed_origins.split(",") if v.strip()]
        if self.app_env=="cloud" and not origins and os.getenv("RENDER")=="true":
            # Render provides its actual service URL, not a client-supplied header.
            url=os.getenv("RENDER_EXTERNAL_URL","").rstrip("/")
            if url:
                origins=[url]
        return origins
    @model_validator(mode="after")
    def verify_cloud(self):
        if self.app_env not in {"local", "cloud", "test"}:
            raise ValueError("APP_ENV must be local, test or cloud")
        if self.app_env == "cloud":
            if not self.database_url.startswith(("postgresql://", "postgresql+psycopg://")):
                raise ValueError("Cloud mode requires PostgreSQL")
            if not self.cookie_secure or not self.origins or any(urlsplit(x).scheme!="https" or not urlsplit(x).hostname or urlsplit(x).path or urlsplit(x).query or urlsplit(x).fragment or urlsplit(x).username for x in self.origins):
                raise ValueError("Cloud mode requires HTTPS origins and secure cookies")
            if make_url(self.database_url).query.get("sslmode") not in {"require","verify-full"}:
                raise ValueError("Cloud database URL must require TLS")
            if self.database_schema != "eventflow":
                raise ValueError("Cloud requires the dedicated eventflow schema")
        return self

@lru_cache
def settings() -> Settings:
    return Settings()
