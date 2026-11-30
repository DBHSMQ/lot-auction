from fastapi import Request
from sqlalchemy.orm import Session

from app import clock, texts
from app.errors import BusinessError
from app.formatting import as_utc
from app.models import User, UserSession
from app.web import SESSION_COOKIE


def load_user(request: Request, db: Session) -> User | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    session = db.get(UserSession, token)
    if session is None or as_utc(session.expires_at) <= clock.now():
        request.state.drop_session = True
        if session is not None:
            db.delete(session)
            db.commit()
        return None
    user = db.get(User, session.user_id)
    if user is None or user.is_blocked:
        request.state.drop_session = True
        db.query(UserSession).filter(UserSession.token == token).delete()
        if user is not None and user.is_blocked:
            db.query(UserSession).filter(UserSession.user_id == user.id).delete()
        db.commit()
        return None
    return user


def require_user(request: Request, db: Session) -> User:
    user = load_user(request, db)
    if user is None:
        raise BusinessError(401, "auth_required", texts.AUTH_REQUIRED)
    return user


def require_admin(request: Request, db: Session) -> User:
    user = require_user(request, db)
    if user.role != "admin":
        raise BusinessError(403, "forbidden", texts.FORBIDDEN)
    return user
