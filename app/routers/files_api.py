from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_admin
from app.services.admin_files import (
    content_disposition,
    delete_file,
    file_bytes,
    file_public,
    get_file,
    list_files,
    quota_bytes,
    store_uploads,
)
from app.web import enforce_csrf, read_body

router = APIRouter()


def _summary(rows, total: int) -> dict:
    return {
        "items": [file_public(row) for row in rows],
        "total_bytes": total,
        "quota_bytes": quota_bytes(),
    }


@router.get("/admin/files", tags=["admin"], summary="Файлы администратора")
def api_files(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    rows, total = list_files(db, request.query_params.get("q"))
    return _summary(rows, total)


@router.post("/admin/files", tags=["admin"], summary="Загрузить файлы администратора")
async def api_files_upload(request: Request, db: Session = Depends(get_db)):
    user = require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    uploads = data.get("files")
    if not isinstance(uploads, list):
        uploads = []
    rows = await store_uploads(db, user, uploads)
    _listed, total = list_files(db, None)
    return {"items": [file_public(row) for row in rows], "total_bytes": total, "quota_bytes": quota_bytes()}


@router.get("/admin/files/{file_id}/download", tags=["admin"], summary="Скачать файл администратора")
def api_file_download(file_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    row = get_file(db, file_id)
    blob = file_bytes(row)

    def chunks():
        view = memoryview(blob)
        step = 64 * 1024
        for start in range(0, len(view), step):
            yield bytes(view[start : start + step])

    return StreamingResponse(
        chunks(),
        media_type=row.content_type or "application/octet-stream",
        headers={
            "Content-Disposition": content_disposition(row.original_name),
            "Content-Length": str(len(blob)),
        },
    )


@router.delete("/admin/files/{file_id}", tags=["admin"], summary="Удалить файл администратора")
async def api_file_delete(file_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    delete_file(db, file_id)
    _rows, total = list_files(db, None)
    return {"ok": True, "total_bytes": total, "quota_bytes": quota_bytes()}
