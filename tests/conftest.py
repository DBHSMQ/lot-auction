import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "pytest"
DATA.mkdir(parents=True, exist_ok=True)
os.environ["DATABASE_URL"] = f"sqlite:///{DATA / 'test.db'}"
os.environ["ENABLE_TEST_ENDPOINTS"] = "1"
os.environ["PROFILE_SAVE_DELAY_MS"] = "0"
os.environ["SECRET_KEY"] = "test-secret"
os.environ["UPLOAD_DIR"] = str(DATA / "uploads")
os.environ["BCRYPT_ROUNDS"] = "4"
os.environ["PAGE_SIZE"] = "8"
os.environ["SEED_ON_START"] = "0"
os.environ.setdefault("ADMIN_PASSWORD", "TestAdmin-99")
os.environ.setdefault("ADMIN_EMAIL", "admin@test.local")

from app.config import get_settings
from app.database import Base, get_engine, get_sessionmaker, reset_engine

get_settings.cache_clear()
reset_engine()
import app.models  # noqa: E402,F401

Base.metadata.drop_all(get_engine())
Base.metadata.create_all(get_engine())

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.security import hash_password
from app.services.seed import clear_all


@pytest.fixture()
def db():
    session = get_sessionmaker()()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(autouse=True)
def _empty_db(db):
    clear_all(db)
    yield
    clear_all(db)


@pytest.fixture(autouse=True)
def _settings_cache():
    yield
    get_settings.cache_clear()


def admin_password() -> str:
    return get_settings().admin_password


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


def csrf(client: TestClient) -> str:
    client.get("/api/health")
    return client.cookies.get("lot_csrf")


def auth_headers(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": csrf(client)}
