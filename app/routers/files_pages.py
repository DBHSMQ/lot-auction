from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import load_user
from app.errors import BusinessError
from app.formatting import format_bytes
from app.routers.pages import guest_redirect, render
from app.services.admin_files import file_public, list_files, quota_bytes, store_uploads
from app.texts import FORBIDDEN
from app.web import enforce_csrf, read_body, redirect

router = APIRouter()


def _admin_page(request: Request, user):
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    if user.role != "admin":
        return render(request, "error.html", 403, page_id="error", user=user, code=403, message=FORBIDDEN)
    return None


def _quota_view(total: int) -> dict:
    limit = quota_bytes()
    percent = 0 if limit <= 0 else min(100, round(total * 100 / limit))
    return {
        "total_bytes": total,
        "quota_bytes": limit,
        "total_label": format_bytes(total),
        "quota_label": format_bytes(limit),
        "quota_percent": percent,
    }


@router.get("/admin/files", include_in_schema=False)
def files_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _admin_page(request, user)
    if bounced:
        return bounced
    query = request.query_params.get("q") or ""
    rows, total = list_files(db, query)
    return render(
        request,
        "admin_files.html",
        page_id="admin-files",
        user=user,
        files=[file_public(row) for row in rows],
        query=query,
        form_error="",
        **_quota_view(total),
    )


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
    try:
        await store_uploads(db, user, uploads)
    except BusinessError as exc:
        rows, total = list_files(db, "")
        return render(
            request,
            "admin_files.html",
            exc.status_code,
            page_id="admin-files",
            user=user,
            files=[file_public(row) for row in rows],
            query="",
            form_error=exc.detail,
            **_quota_view(total),
        )
    return redirect(request, "/admin/files", flash="Файлы загружены")
