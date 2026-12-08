"""Пароль администратора берётся из окружения и не хранится в репозитории."""

import logging
import secrets

from sqlalchemy.orm import Session

from app import clock
from app.config import get_settings
from app.models import User
from app.security import hash_password

logger = logging.getLogger("lot")
_GENERATED: str | None = None


def reset_generated_admin_password() -> None:
    global _GENERATED
    _GENERATED = None


def admin_email() -> str:
    raw = (get_settings().admin_email or "").strip().lower()
    if not raw or "@" not in raw:
        return "admin@test.local"
    return raw


def admin_password() -> str:
    """Пароль из ADMIN_PASSWORD. Если переменная пустая — один случайный на процесс.

    Случайное значение в журнал не пишется, только сам факт генерации.
    """

    configured = (get_settings().admin_password or "").strip()
    if configured:
        return configured
    global _GENERATED
    if _GENERATED is None:
        _GENERATED = secrets.token_urlsafe(24)
        logger.warning(
            "ADMIN_PASSWORD не задан: сгенерирован случайный пароль администратора. Значение в журнал не пишется."
        )
    return _GENERATED


def sync_admin(db: Session) -> User:
    """Создаёт администратора или обновляет пароль уже существующего."""

    email = admin_email()
    user = db.query(User).filter(User.email == email).one_or_none()
    password_hash = hash_password(admin_password())
    if user is None:
        user = User(
            email=email,
            password_hash=password_hash,
            display_name="Администратор",
            role="admin",
            is_blocked=False,
            created_at=clock.now(),
        )
        db.add(user)
    else:
        user.password_hash = password_hash
        user.role = "admin"
    db.commit()
    db.refresh(user)
    return user
