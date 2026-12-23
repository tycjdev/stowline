from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HAULBOOK_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://haulbook:haulbook@localhost:5432/haulbook"
    static_dir: Path | None = None  # the web pages, served at /
    cookie_secure: bool = False  # set true when served over HTTPS
    session_days: int = 14


@lru_cache
def get_settings() -> Settings:
    return Settings()
