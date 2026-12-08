from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_admin
from app.errors import BusinessError
from app.services.admin_files import (
    MISSING,
    browser_state,
    coerce_folder_id,
    content_disposition,
    create_folder,
    delete_file,
    delete_folder,
    file_bytes,
    file_kind,
    file_public,
    files_payload,
    folder_public,
    get_file,
    list_files,
    move_items,
    quota_bytes,
    store_uploads,
    update_file,
    update_folder,
    zip_folder,
    zip_selection,
    _files_meta,
    _folders,
)
from app.texts import FOLDER_NOT_FOUND
from app.web import enforce_csrf, read_body

router = APIRouter()


def _stream(blob: bytes, filename: str, media_type: str, *, inline: bool = False) -> StreamingResponse:
    def chunks():
        view = memoryview(blob)
        step = 64 * 1024
        for start in range(0, len(view), step):
            yield bytes(view[start : start + step])

    return StreamingResponse(
        chunks(),
        media_type=media_type,
        headers={
            "Content-Disposition": content_disposition(filename, inline=inline),
            "Content-Length": str(len(blob)),
        },
    )


def _id_list(raw: object) -> list[int]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise BusinessError(422, "validation_error", "Ожидался список id", {"items": "Ожидался список id"})
    result: list[int] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int):
            raise BusinessError(422, "validation_error", "Ожидался список id", {"items": "Ожидался список id"})
        result.append(item)
    return result


@router.get("/admin/files", tags=["admin"], summary="Файлы администратора")
def api_files(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    rows, total = list_files(db, request.query_params.get("q"))
    return {"items": files_payload(db, rows), "total_bytes": total, "quota_bytes": quota_bytes()}


@router.post("/admin/files", tags=["admin"], summary="Загрузить файлы или папку в текущую папку")
async def api_files_upload(request: Request, db: Session = Depends(get_db)):
    user = require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    uploads = data.get("files")
    if not isinstance(uploads, list):
        uploads = []
    paths = data.get("paths")
    if isinstance(paths, str):
        paths = [paths]
    if paths is not None and not isinstance(paths, list):
        paths = [str(paths)]
    folder_id = coerce_folder_id(data.get("folder_id")) if "folder_id" in data else None
    rows = await store_uploads(db, user, uploads, folder_id=folder_id, paths=paths)
    _listed, total = list_files(db, None)
    return {"items": [file_public(row) for row in rows], "total_bytes": total, "quota_bytes": quota_bytes()}


@router.get("/admin/files/{file_id}/download", tags=["admin"], summary="Скачать файл администратора")
def api_file_download(file_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    row = get_file(db, file_id)
    inline = request.query_params.get("inline") == "1" and file_kind(row.content_type, row.original_name) == "image"
    return _stream(file_bytes(row), row.original_name, row.content_type or "application/octet-stream", inline=inline)


@router.patch("/admin/files/{file_id}", tags=["admin"], summary="Переименовать или переместить файл")
async def api_file_update(file_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    updated = update_file(
        db,
        file_id,
        name=data.get("name") if "name" in data else MISSING,
        folder_id=coerce_folder_id(data.get("folder_id")) if "folder_id" in data else MISSING,
    )
    return {"file": file_public(updated)}


@router.delete("/admin/files/{file_id}", tags=["admin"], summary="Удалить файл администратора")
async def api_file_delete(file_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    delete_file(db, file_id)
    _rows, total = list_files(db, None)
    return {"ok": True, "total_bytes": total, "quota_bytes": quota_bytes()}


@router.get("/admin/folders/{folder_ref}/children", tags=["admin"], summary="Содержимое папки, root — корень")
def api_folder_children(folder_ref: str, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    if folder_ref != "root" and not folder_ref.isdigit():
        raise BusinessError(404, "not_found", FOLDER_NOT_FOUND)
    folder_id = None if folder_ref == "root" else int(folder_ref)
    state = browser_state(db, folder_id, request.query_params.get("q"), request.query_params.get("sort"))
    return {
        "folder": None
        if state["current_id"] is None
        else {"id": state["current_id"], "name": state["current_name"]},
        "breadcrumbs": state["breadcrumbs"],
        "folders": state["folders"],
        "files": state["files"],
        "sort": state["sort"],
        "query": state["query"],
        "total_bytes": state["total_bytes"],
        "quota_bytes": state["quota_bytes"],
    }


@router.post("/admin/folders", tags=["admin"], summary="Создать папку")
async def api_folder_create(request: Request, db: Session = Depends(get_db)):
    user = require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    parent_id = coerce_folder_id(data.get("parent_id")) if "parent_id" in data else None
    folder = create_folder(db, user, data.get("name"), parent_id)
    return {"folder": folder_public(folder, _folders(db), _files_meta(db))}


@router.patch("/admin/folders/{folder_id}", tags=["admin"], summary="Переименовать или переместить папку")
async def api_folder_update(folder_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    folder = update_folder(
        db,
        folder_id,
        name=data.get("name") if "name" in data else MISSING,
        parent_id=coerce_folder_id(data.get("parent_id")) if "parent_id" in data else MISSING,
    )
    return {"folder": folder_public(folder, _folders(db), _files_meta(db))}


@router.delete("/admin/folders/{folder_id}", tags=["admin"], summary="Удалить папку вместе с содержимым")
async def api_folder_delete(folder_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    result = delete_folder(db, folder_id)
    _rows, total = list_files(db, None)
    result["total_bytes"] = total
    result["quota_bytes"] = quota_bytes()
    return result


@router.get("/admin/folders/{folder_id}/download", tags=["admin"], summary="Скачать папку архивом zip")
def api_folder_download(folder_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    blob, filename = zip_folder(db, folder_id)
    return _stream(blob, filename, "application/zip")


@router.post("/admin/items/move", tags=["admin"], summary="Переместить несколько файлов и папок")
async def api_items_move(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    if "folder_id" not in data:
        raise BusinessError(422, "validation_error", "Укажите папку назначения", {"folder_id": "Укажите папку назначения"})
    result = move_items(db, _id_list(data.get("file_ids")), _id_list(data.get("folder_ids")), coerce_folder_id(data.get("folder_id")))
    return result


@router.post("/admin/items/download", tags=["admin"], summary="Скачать выбранные файлы и папки архивом zip")
async def api_items_download(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    blob, filename = zip_selection(db, _id_list(data.get("file_ids")), _id_list(data.get("folder_ids")))
    return _stream(blob, filename, "application/zip")
