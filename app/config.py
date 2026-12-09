from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.constants import PAGE_SIZE_DEFAULT, PROFILE_SAVE_DELAY_MS_DEFAULT


def normalize_database_url(url: str) -> str:
    """Приводит postgres:// и postgresql:// к драйверу psycopg3.

    Render, Railway и Fly отдают ссылку без +psycopg. Локальный SQLite не трогаем.
    """
    cleaned = url.strip()
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        cleaned = "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./data/lot.db"
    secret_key: str = "dev-secret-change-me"
    enable_test_endpoints: bool = False
    profile_save_delay_ms: int = PROFILE_SAVE_DELAY_MS_DEFAULT
    upload_dir: str = "./data/uploads"
    bcrypt_rounds: int = 12
    page_size: int = PAGE_SIZE_DEFAULT
    port: int = 8471
    seed_on_start: bool = True
    admin_email: str = "admin@test.local"
    admin_password: str = ""
    test_reset_token: str = ""
    max_upload_mb: int = 1024
    max_total_storage_mb: int = 1024

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        return normalize_database_url(str(value))

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
