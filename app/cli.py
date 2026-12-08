"""Команды стенда: миграции, сид, сброс и запуск сервера."""

import argparse
import sys
import time
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.config import get_settings
from app.database import get_sessionmaker, reset_engine

ROOT = Path(__file__).resolve().parents[1]


def _alembic() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", get_settings().database_url)
    return cfg


def ensure_sqlite_parent() -> None:
    url = get_settings().database_url
    if not url.startswith("sqlite"):
        return
    raw = url.removeprefix("sqlite:///")
    if raw in {":memory:", ""}:
        return
    Path(raw).expanduser().parent.mkdir(parents=True, exist_ok=True)


def wait_for_database() -> None:
    ensure_sqlite_parent()
    settings = get_settings()
    if settings.is_sqlite:
        return
    last: Exception | None = None
    for attempt in range(30):
        try:
            engine = create_engine(settings.database_url, pool_pre_ping=True)
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            engine.dispose()
            return
        except Exception as exc:  # база хоста может просыпаться десятки секунд
            last = exc
            print(f"Жду базу, попытка {attempt + 1}/30: {exc}", file=sys.stderr)
            time.sleep(1)
    raise SystemExit(f"База недоступна: {last}")


def upgrade() -> None:
    ensure_sqlite_parent()
    command.upgrade(_alembic(), "head")


def seed_if_empty() -> None:
    reset_engine()
    db = get_sessionmaker()()
    try:
        from app.services.admin_account import sync_admin
        from app.services.seed import seed

        seed(db)
        sync_admin(db)
    finally:
        db.close()


def reset() -> None:
    if not get_settings().enable_test_endpoints:
        raise SystemExit("Сброс выключен. Задайте ENABLE_TEST_ENDPOINTS=1.")
    reset_engine()
    db = get_sessionmaker()()
    try:
        from app.services.seed import reset_database

        reset_database(db)
    finally:
        db.close()


def serve() -> None:
    import uvicorn

    wait_for_database()
    upgrade()
    if get_settings().seed_on_start:
        seed_if_empty()
    port = get_settings().port
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=port,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="lot", description="Учебный аукцион «Лот»")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="Накатить миграции и засеять пустую базу")
    sub.add_parser("upgrade", help="Только миграции")
    sub.add_parser("seed", help="Засеять, если пользователей ещё нет")
    sub.add_parser("reset", help="Очистить и засеять заново, нужен ENABLE_TEST_ENDPOINTS=1")
    sub.add_parser("serve", help="Миграции, сид и HTTP-сервер")
    args = parser.parse_args()
    if args.command == "init":
        wait_for_database()
        upgrade()
        seed_if_empty()
    elif args.command == "upgrade":
        wait_for_database()
        upgrade()
    elif args.command == "seed":
        wait_for_database()
        upgrade()
        seed_if_empty()
    elif args.command == "reset":
        wait_for_database()
        upgrade()
        reset()
    elif args.command == "serve":
        serve()


if __name__ == "__main__":
    main()
