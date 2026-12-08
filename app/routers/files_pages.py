from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import load_user
from app.errors import BusinessError
from app.routers.pages import guest_redirect, render
from app.services.admin_files import browser_state, coerce_folder_id, quota_bytes, store_uploads
from app.texts import FORBIDDEN, FOLDER_NOT_FOUND
from app.web import enforce_csrf, read_body, redirect

router = APIRouter()


def _admin_page(request: Request, user):
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    if user.role != "admin":
        return render(request, "error.html", 403, page_id="error", user=user, code=403, message=FORBIDDEN)
    return None


def _drive_bytes(size: int) -> str:
    value = max(0, int(size))
    if value < 1024:
        return f"{value} Б"
    chosen_step, chosen_unit = 1024, "КБ"
    for step, unit in ((1024, "КБ"), (1024**2, "МБ"), (1024**3, "ГБ")):
        if value < step * 1024 or unit == "ГБ":
            chosen_step, chosen_unit = step, unit
            break
    amount = value / chosen_step
    if abs(amount - round(amount)) < 0.05:
        text = str(int(round(amount)))
    else:
        text = f"{amount:.1f}".replace(".", ",")
    return f"{text} {chosen_unit}"


def _show(request: Request, db: Session, user, folder_id: int | None, status: int = 200, form_error: str = ""):
    try:
        state = browser_state(db, folder_id, request.query_params.get("q"), request.query_params.get("sort"))
    except BusinessError as exc:
        return render(request, "error.html", exc.status_code, page_id="error", user=user, code=exc.status_code, message=exc.detail)
    limit = quota_bytes()
    total = state["total_bytes"]
    percent = 0 if limit <= 0 else min(100, round(total * 100 / limit))
    return render(
        request,
        "admin_files.html",
        status,
        page_id="admin-files",
        user=user,
        form_error=form_error,
        quota_percent=percent,
        total_label=_drive_bytes(total),
        quota_label=_drive_bytes(limit),
        **state,
    )


def _folder_from_query(raw: object) -> int | None:
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return coerce_folder_id(raw)
    except BusinessError as exc:
        if exc.status_code == 404:
            raise
        raise BusinessError(404, "not_found", FOLDER_NOT_FOUND) from exc


@router.get("/admin/files/f/{folder_id}", include_in_schema=False)
def files_in_folder(folder_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _admin_page(request, user)
    if bounced:
        return bounced
    return _show(request, db, user, folder_id)


@router.get("/admin/files", include_in_schema=False)
def files_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _admin_page(request, user)
    if bounced:
        return bounced
    try:
        folder_id = _folder_from_query(request.query_params.get("folder"))
    except BusinessError as exc:
        return render(request, "error.html", exc.status_code, page_id="error", user=user, code=exc.status_code, message=exc.detail)
    return _show(request, db, user, folder_id)


@router.post("/admin/files", include_in_schema=False)
async def files_upload(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _admin_page(request, user)
    if bounced:
        return bounced
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    uploads = data.get("files")
    if not isinstance(uploads, list):
        uploads = []
    paths = data.get("paths")
    if isinstance(paths, str):
        paths = [paths]
    folder_id = None
    try:
        if "folder_id" in data:
            folder_id = coerce_folder_id(data.get("folder_id"))
        await store_uploads(db, user, uploads, folder_id=folder_id, paths=paths if isinstance(paths, list) else None)
    except BusinessError as exc:
        if exc.status_code == 404:
            return render(request, "error.html", exc.status_code, page_id="error", user=user, code=exc.status_code, message=exc.detail)
        return _show(request, db, user, folder_id, exc.status_code, exc.detail)
    target = "/admin/files" if folder_id is None else f"/admin/files/f/{folder_id}"
    return redirect(request, target, flash="Файлы загружены")
