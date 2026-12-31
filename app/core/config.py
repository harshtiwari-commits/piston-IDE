"""Application settings.

Values come from environment variables (or a local ``.env`` file).
Production (Render) MUST set every secret explicitly — see ``.env.example``
and the final PRD §8.3 / §14.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- server ---------------------------------------------------------
    port: int = 8080
    allowed_origins: str = "http://localhost:3000"
    # Worker (job queue consumer). Disable in tests / multi-instance dev.
    worker_enabled: bool = True
    worker_poll_interval_seconds: float = 0.5
    # Global cap on simultaneous Piston calls across all jobs (PRD §11.3).
    # Start at 4, tune by load test, never exceed allocated VM vCPUs.
    worker_concurrency: int = 4
    job_lease_seconds: int = 180
    job_max_attempts: int = 40

    # --- database --------------------------------------------------------
    # Production: postgresql+asyncpg://... (Render). Dev default: SQLite file.
    database_url: str = "sqlite+aiosqlite:///./coding_relay.db"

    # --- auth ------------------------------------------------------------
    admin_password: str = ""
    # Signs admin + station tokens. MUST be a long random value in production.
    auth_secret: str = "dev-only-change-me-in-production"
    admin_token_seconds: int = 24 * 3600
    station_token_seconds: int = 12 * 3600

    # --- judging ----------------------------------------------------------
    # "fake"  -> deterministic in-process runner for dev/tests (never prod).
    # "piston" -> real self-hosted Piston behind the auth proxy + tunnel.
    runner_mode: str = "fake"
    submit_cooldown_seconds: int = 15
    max_source_bytes: int = 100_000
    max_input_bytes: int = 100_000

    # Piston connection (only used when runner_mode == "piston").
    piston_base_url: str = ""  # e.g. https://runner.example.com
    piston_secret: str = ""  # shared secret checked by the runner auth proxy
    piston_timeout_seconds: float = 30.0
    # Cloudflare Access service-token credentials (optional defense in depth).
    cf_access_client_id: str = ""
    cf_access_client_secret: str = ""
    # Exact frozen version selectors (PRD §10.3 / Appendix A). "*" = latest
    # installed; production MUST pin exact versions after Phase 1.
    piston_version_c: str = "*"
    piston_version_cpp: str = "*"
    piston_version_python: str = "*"
    piston_version_java: str = "*"
    piston_version_javascript: str = "*"

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    def piston_version(self, language: str) -> str:
        return {
            "c": self.piston_version_c,
            "cpp": self.piston_version_cpp,
            "python": self.piston_version_python,
            "java": self.piston_version_java,
            "javascript": self.piston_version_javascript,
        }.get(language, "*")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
