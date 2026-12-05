from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    data_dir: Path = Path("/data")
    base_currency: str = "EUR"
    language: str = "en"
    tz: str = "UTC"

    # HTTP basic auth for the dashboard; empty disables it (e.g. behind an auth proxy)
    auth_user: str = "admin"
    auth_password: str = ""

    # bearer token for POST /api/ingest/email; empty disables the endpoint
    ingest_token: str = ""

    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""
    imap_folder: str = "INBOX"
    imap_lookback_days: int = 60
    imap_interval_min: int = 30

    # comma-separated Apprise URLs, e.g. tgram://token/chat_id
    notify_urls: str = ""

    fx_enabled: bool = True
    rules_path: Path = Path("/data/rules.yml")

    spike_ratio: float = 1.5
    spike_min_delta: float = 5.0
    missing_grace_days: int = 7
    stale_source_hours: int = 48

    @property
    def db_path(self) -> Path:
        return self.data_dir / "cloudtab.db"

    @property
    def docs_dir(self) -> Path:
        return self.data_dir / "documents"

    @property
    def imap_enabled(self) -> bool:
        return bool(self.imap_host and self.imap_user and self.imap_password)


@lru_cache
def get_settings() -> Settings:
    return Settings()
