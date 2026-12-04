"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central settings for the AI On-Call Engineer API."""

    app_name: str = "oncall-agent"
    env: str = "dev"
    log_level: str = "INFO"

    jwt_secret_key: str = "dev-secret-key-change-me-at-least-32-bytes"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60

    database_url: str = "postgresql+psycopg://oncall:oncall_pass@localhost:5432/oncall_db"
    redis_url: str = "redis://localhost:6379/0"
    alert_webhook_secret: str = "dev-alert-secret"

    loki_url: str = "http://localhost:3100"
    prometheus_url: str = "http://localhost:9090"
    github_token: str = ""

    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_fast_model: str = "gpt-4o-mini"
    llm_strong_model: str = "gpt-4o"
    agent_max_steps: int = 15
    agent_max_cost_usd: float = 0.25

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
