from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


_engine = None
_SessionLocal = None


def get_engine():
    global _engine, _SessionLocal
    if _engine is not None:
        return _engine
    settings = get_settings()
    if settings.is_sqlite:
        connect_args = {"check_same_thread": False}
        pool_kwargs = {}
    else:
        # Fly Developer Postgres будится до 25 секунд и держит не больше 20 соединений.
        connect_args = {"connect_timeout": 30}
        pool_kwargs = {"pool_size": 3, "max_overflow": 2, "pool_recycle": 300}
    _engine = create_engine(
        settings.database_url,
        connect_args=connect_args,
        pool_pre_ping=True,
        **pool_kwargs,
    )
    if settings.is_sqlite:

        @event.listens_for(_engine, "connect")
        def _sqlite_fk(dbapi_connection, _record):  # noqa: ANN001
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    _SessionLocal = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False)
    return _engine


def get_sessionmaker():
    get_engine()
    return _SessionLocal


def get_db() -> Generator[Session, None, None]:
    db = get_sessionmaker()()
    try:
        yield db
    finally:
        db.close()


def reset_engine() -> None:
    """Сбрасывает кэш движка. Нужен тестам, которые меняют DATABASE_URL."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None
