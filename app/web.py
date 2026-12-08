import json
from urllib.parse import quote, unquote

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.errors import BusinessError
from app.security import new_token, safe_equals
from app.texts import CSRF

CSRF_COOKIE = "lot_csrf"
SESSION_COOKIE = "lot_session"
FLASH_COOKIE = "lot_flash"
SESSION_MAX_AGE = 7 * 24 * 3600


def safe_next(value: str | None) -> str:
    if not value:
        return "/"
    if not value.startswith("/") or value.startswith("//") or "\\" in value or "\n" in value:
        return "/"
    return value


def error_payload(exc: BusinessError) -> dict:
    return {"code": exc.code, "detail": exc.detail, "fields": exc.fields, "meta": exc.meta}


def json_error(exc: BusinessError) -> JSONResponse:
    headers = {}
    retry = exc.meta.get("retry_after_seconds")
    if retry is not None:
        headers["Retry-After"] = str(retry)
    return JSONResponse(error_payload(exc), status_code=exc.status_code, headers=headers)


def read_flash(raw: str | None) -> dict | None:
    if not raw:
        return None
    variant, _, message = unquote(raw).partition("|")
    if variant not in {"info", "success", "error"} or not message:
        return None
    return {"variant": variant, "message": message[:300]}


def set_flash(response, message: str, variant: str = "success") -> None:
    clean = " ".join(message.split())[:300]
    response.set_cookie(
        FLASH_COOKIE,
        quote(f"{variant}|{clean}", safe=""),
        max_age=120,
        path="/",
        samesite="lax",
    )


def remember_session(response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        max_age=SESSION_MAX_AGE,
        path="/",
    )


def forget_session(response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


def redirect(
    request: Request,
    url: str,
    *,
    flash: str | None = None,
    variant: str = "success",
    session_token: str | None = None,
    drop_session: bool = False,
) -> RedirectResponse:
    if flash:
        request.state.keep_flash = True
    response = RedirectResponse(url, status_code=303)
    if flash:
        set_flash(response, flash, variant)
    if session_token:
        remember_session(response, session_token)
    if drop_session:
        forget_session(response)
    return response


def enforce_csrf(request: Request, form_token: object | None = None) -> None:
    if request.url.path.startswith("/api/testing"):
        return
    header = request.headers.get("x-csrf-token")
    supplied = header if header else form_token if isinstance(form_token, str) else None
    if isinstance(supplied, str):
        supplied = supplied.strip()
    else:
        supplied = None
    if not safe_equals(request.cookies.get(CSRF_COOKIE), supplied):
        raise BusinessError(403, "csrf", CSRF)


_FILE_KEYS = {"photos", "photo"}
_FILE_LIST_KEYS = {"files"}
_MULTI_KEYS = {"remove_image_ids", "paths"}


async def _parse_request(request: Request) -> tuple[dict, object | None, list]:
    from app.texts import BAD_JSON

    ctype = request.headers.get("content-type", "")
    if "application/json" in ctype:
        raw = await request.body()
        if not raw or not raw.strip():
            return {}, None, []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise BusinessError(400, "bad_json", BAD_JSON) from exc
        if not isinstance(data, dict):
            raise BusinessError(400, "bad_json", BAD_JSON)
        return data, None, []
    form = await request.form()
    data: dict = {}
    upload = None
    photos: list = []
    for key, value in form.multi_items():
        if key == "image":
            upload = value
            continue
        if key == "avatar" and hasattr(value, "filename"):
            data["avatar"] = value
            continue
        if key in _FILE_LIST_KEYS and hasattr(value, "filename"):
            bucket = data.get(key)
            if not isinstance(bucket, list):
                bucket = []
            bucket.append(value)
            data[key] = bucket
            continue
        if key in _FILE_KEYS and hasattr(value, "filename"):
            photos.append(value)
            continue
        if hasattr(value, "filename"):
            continue
        if key in _MULTI_KEYS:
            bucket = data.get(key)
            if not isinstance(bucket, list):
                bucket = [] if bucket is None else [bucket]
            bucket.append(value)
            data[key] = bucket
            continue
        data[key] = value
    return data, upload, photos


async def read_body(request: Request) -> tuple[dict, object | None]:
    data, upload, _photos = await _parse_request(request)
    return data, upload


async def read_body_files(request: Request) -> tuple[dict, list]:
    data, upload, photos = await _parse_request(request)
    files: list = []
    if upload is not None:
        files.append(upload)
    files.extend(photos)
    return data, files


def parse_bool(raw: object) -> bool | None:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return None


def ensure_csrf_token(request: Request) -> str:
    token = getattr(request.state, "csrf_token", None)
    if token:
        return token
    token = request.cookies.get(CSRF_COOKIE) or new_token()
    request.state.csrf_token = token
    return token
