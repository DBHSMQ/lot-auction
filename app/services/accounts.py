import asyncio
from datetime import timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import clock, texts
from app.config import get_settings
from app.constants import LOGIN_MAX_FAILURES, LOGIN_WINDOW_SECONDS, SESSION_DAYS
from app.errors import BusinessError, validation_error
from app.formatting import as_utc
from app.models import Category, LoginAttempt, Lot, User, UserSession
from app.security import hash_password, like_pattern, new_token, normalize_text, slugify, verify_password
from app.validators import (
    validate_category_name,
    validate_display_name,
    validate_email,
    validate_password,
    validate_phone,
    validate_search,
)


def register_user(db: Session, email: object, password: object, display_name: object) -> User:
    normalized, email_error = validate_email(email)
    name, name_error = validate_display_name(display_name)
    password_error = validate_password(password)
    fields: dict[str, str] = {}
    if email_error:
        fields["email"] = email_error
    if name_error:
        fields["display_name"] = name_error
    if password_error:
        fields["password"] = password_error
    if fields:
        raise validation_error(fields)
    assert normalized and name and isinstance(password, str)
    if db.query(User).filter(User.email == normalized).one_or_none():
        raise BusinessError(409, "email_taken", texts.EMAIL_TAKEN, {"email": texts.EMAIL_TAKEN})
    user = User(
        email=normalized,
        password_hash=hash_password(password),
        display_name=name,
        role="user",
        is_blocked=False,
        created_at=clock.now(),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _failures(db: Session, email: str) -> list[LoginAttempt]:
    window_start = clock.now() - timedelta(seconds=LOGIN_WINDOW_SECONDS)
    return (
        db.query(LoginAttempt)
        .filter(LoginAttempt.email == email, LoginAttempt.created_at >= window_start)
        .order_by(LoginAttempt.created_at.asc())
        .all()
    )


def assert_login_allowed(db: Session, email: str) -> None:
    attempts = _failures(db, email)
    if len(attempts) < LOGIN_MAX_FAILURES:
        return
    oldest = as_utc(attempts[0].created_at)
    retry = int((oldest + timedelta(seconds=LOGIN_WINDOW_SECONDS) - clock.now()).total_seconds())
    raise BusinessError(
        429,
        "login_rate_limited",
        texts.LOGIN_LIMIT,
        meta={"retry_after_seconds": max(1, retry)},
    )


def authenticate(db: Session, email: object, password: object) -> User:
    fields: dict[str, str] = {}
    normalized, email_error = validate_email(email)
    if email_error:
        fields["email"] = email_error
    if password is None or str(password) == "":
        fields["password"] = texts.LOGIN_PASSWORD_REQUIRED
    if fields:
        raise validation_error(fields)
    assert normalized is not None
    assert_login_allowed(db, normalized)
    user = db.query(User).filter(User.email == normalized).one_or_none()
    supplied = str(password)
    if user is None or not verify_password(supplied, user.password_hash):
        db.add(LoginAttempt(email=normalized, created_at=clock.now()))
        db.commit()
        raise BusinessError(401, "invalid_credentials", texts.LOGIN_BAD)
    if user.is_blocked:
        raise BusinessError(403, "account_blocked", texts.LOGIN_BLOCKED)
    db.query(LoginAttempt).filter(LoginAttempt.email == normalized).delete()
    db.commit()
    return user


def create_session(db: Session, user: User) -> str:
    token = new_token()
    moment = clock.now()
    db.add(
        UserSession(
            token=token,
            user_id=user.id,
            created_at=moment,
            expires_at=moment + timedelta(days=SESSION_DAYS),
        )
    )
    db.commit()
    return token


def revoke_session(db: Session, token: str | None) -> None:
    if not token:
        return
    db.query(UserSession).filter(UserSession.token == token).delete()
    db.commit()


async def apply_profile_delay() -> None:
    delay = get_settings().profile_save_delay_ms
    if delay > 0:
        await asyncio.sleep(delay / 1000)


MISSING = object()


def update_profile(
    db: Session,
    user: User,
    display_name: object,
    current_password: object,
    new_password: object,
    phone: object = MISSING,
    email: object = MISSING,
    contact_email: object = MISSING,
) -> User:
    name, name_error = validate_display_name(display_name)
    fields: dict[str, str] = {}
    if name_error:
        fields["display_name"] = name_error
    current = "" if current_password is None else str(current_password)
    new = "" if new_password is None else str(new_password)
    if current or new:
        if not current:
            fields["current_password"] = texts.CURRENT_PASSWORD
        if not new:
            fields["new_password"] = texts.NEW_PASSWORD_REQUIRED
        elif validate_password(new):
            fields["new_password"] = texts.PASSWORD_RULES
    normalized_phone = None
    if phone is not MISSING:
        normalized_phone, phone_error = validate_phone(phone)
        if phone_error:
            fields["phone"] = phone_error
    normalized_email = None
    email_conflict = False
    if email is not MISSING:
        normalized_email, email_error = validate_email(email)
        if email_error or normalized_email is None:
            fields["email"] = email_error or texts.EMAIL_INVALID
        elif normalized_email != user.email:
            taken = db.query(User).filter(User.email == normalized_email, User.id != user.id).first()
            if taken is not None:
                fields["email"] = texts.EMAIL_TAKEN
                email_conflict = True
    normalized_contact = None
    if contact_email is not MISSING:
        if contact_email is None or str(contact_email).strip() == "":
            normalized_contact = None
        else:
            normalized_contact, contact_error = validate_email(contact_email)
            if contact_error or normalized_contact is None:
                fields["contact_email"] = contact_error or texts.EMAIL_INVALID
    if fields:
        if email_conflict and set(fields) == {"email"}:
            raise BusinessError(409, "email_taken", texts.EMAIL_TAKEN, {"email": texts.EMAIL_TAKEN})
        raise validation_error(fields)
    if new:
        if not verify_password(current, user.password_hash):
            raise BusinessError(400, "password_mismatch", texts.PASSWORD_MISMATCH, {"current_password": texts.PASSWORD_MISMATCH})
        user.password_hash = hash_password(new)
    assert name is not None
    user.display_name = name
    if phone is not MISSING:
        user.phone = normalized_phone
    if email is not MISSING and normalized_email is not None:
        user.email = normalized_email
    if contact_email is not MISSING:
        user.contact_email = normalized_contact
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise BusinessError(409, "email_taken", texts.EMAIL_TAKEN, {"email": texts.EMAIL_TAKEN}) from exc
    db.refresh(user)
    return user


def list_users(db: Session, query: object) -> list[User]:
    text, error = validate_search(query)
    if error:
        raise validation_error({"q": error})
    stmt = db.query(User)
    if text:
        stmt = stmt.filter(User.email.like(like_pattern(text), escape="\\"))
    return stmt.order_by(User.id.asc()).all()


def set_blocked(db: Session, actor: User, user_id: int, blocked: bool) -> User:
    target = db.get(User, user_id)
    if target is None:
        raise BusinessError(404, "not_found", texts.USER_NOT_FOUND)
    if target.id == actor.id:
        raise BusinessError(400, "cannot_block_self", texts.CANNOT_BLOCK_SELF)
    if target.role == "admin":
        raise BusinessError(400, "cannot_block_admin", texts.CANNOT_BLOCK_ADMIN)
    target.is_blocked = blocked
    if blocked:
        db.query(UserSession).filter(UserSession.user_id == target.id).delete()
    db.commit()
    db.refresh(target)
    return target


def _unique_slug(db: Session, name: str, ignore_id: int | None = None) -> str:
    base = slugify(name)[:60].strip("-") or "category"
    slug = base
    number = 2
    while True:
        found = db.query(Category).filter(Category.slug == slug).one_or_none()
        if found is None or found.id == ignore_id:
            return slug
        slug = f"{base}-{number}"
        number += 1


def create_category(db: Session, name: object) -> Category:
    cleaned, error = validate_category_name(name)
    if error or cleaned is None:
        raise validation_error({"name": error or texts.CATEGORY_NAME_RULES})
    norm = normalize_text(cleaned)
    if db.query(Category).filter(Category.name_norm == norm).one_or_none():
        raise BusinessError(409, "category_taken", texts.CATEGORY_TAKEN, {"name": texts.CATEGORY_TAKEN})
    category = Category(
        name=cleaned,
        name_norm=norm,
        slug=_unique_slug(db, cleaned),
        is_active=True,
        created_at=clock.now(),
    )
    db.add(category)
    db.commit()
    db.refresh(category)
    return category


def update_category(db: Session, category_id: int, name: object | None, is_active: bool | None) -> Category:
    category = db.get(Category, category_id)
    if category is None:
        raise BusinessError(404, "not_found", texts.CATEGORY_NOT_FOUND)
    if name is None and is_active is None:
        raise validation_error({"name": texts.CATEGORY_NAME_RULES})
    if name is not None:
        cleaned, error = validate_category_name(name)
        if error or cleaned is None:
            raise validation_error({"name": error or texts.CATEGORY_NAME_RULES})
        norm = normalize_text(cleaned)
        taken = db.query(Category).filter(Category.name_norm == norm, Category.id != category.id).one_or_none()
        if taken:
            raise BusinessError(409, "category_taken", texts.CATEGORY_TAKEN, {"name": texts.CATEGORY_TAKEN})
        category.name = cleaned
        category.name_norm = norm
        category.slug = _unique_slug(db, cleaned, ignore_id=category.id)
    if is_active is not None:
        category.is_active = is_active
    db.commit()
    db.refresh(category)
    return category


def delete_category(db: Session, category_id: int) -> None:
    category = db.get(Category, category_id)
    if category is None:
        raise BusinessError(404, "not_found", texts.CATEGORY_NOT_FOUND)
    used = db.query(Lot).filter(Lot.category_id == category.id).count()
    if used:
        raise BusinessError(409, "category_in_use", texts.CATEGORY_IN_USE)
    db.delete(category)
    db.commit()
