import os

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.database import get_db, get_sessionmaker
from app.deps import require_admin
from app.errors import BusinessError, validation_error
from app.services.admin_files import (
    MISSING,
    append_chunk,
    begin_upload,
    browser_state,
    coerce_folder_id,
    complete_upload,
    content_disposition,
    create_folder,
    delete_file,
    delete_folder,
    file_kind,
    file_public,
    files_payload,
    folder_public,
    get_file,
    iter_file_chunks,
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


def _chunk_bytes() -> int:
    from app.services import admin_files

    return admin_files.CHUNK_BYTES


def _stream_file(file_id: int, size: int, filename: str, media_type: str, *, inline: bool = False) -> StreamingResponse:
    def generate():
        session = get_sessionmaker()()
        try:
            yield from iter_file_chunks(session, file_id)
        finally:
            session.close()

    return StreamingResponse(
        generate(),
        media_type=media_type,
        headers={
            "Content-Disposition": content_disposition(filename, inline=inline),
            "Content-Length": str(size),
        },
    )


def _stream_path(path: str, filename: str, media_type: str) -> StreamingResponse:
    size = os.path.getsize(path)
    step = _chunk_bytes()

    def generate():
        try:
            with open(path, "rb") as handle:
                while True:
                    block = handle.read(step)
                    if not block:
                        break
                    yield block
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    return StreamingResponse(
        generate(),
        media_type=media_type,
        headers={
            "Content-Disposition": content_disposition(filename),
            "Content-Length": str(size),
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


@router.post("/admin/files/uploads", tags=["admin"], summary="Начать загрузку файла кусками")
async def api_upload_begin(request: Request, db: Session = Depends(get_db)):
    user = require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    folder_id = coerce_folder_id(data.get("folder_id")) if "folder_id" in data else None
    row = begin_upload(
        db,
        user,
        name=data.get("name"),
        path=data.get("path"),
        folder_id=folder_id,
        size=data.get("size"),
        content_type=data.get("content_type"),
    )
    return {
        "upload": {
            "id": row.id,
            "chunk_bytes": _chunk_bytes(),
            "size": int(row.size or 0),
            "folder_id": row.folder_id,
        }
    }


@router.put("/admin/files/uploads/{file_id}/chunks", tags=["admin"], summary="Дописать кусок файла")
async def api_upload_chunk(file_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    enforce_csrf(request, None)
    raw = request.query_params.get("seq")
    if raw is None or not str(raw).isdigit():
        raise validation_error({"seq": "Укажите номер куска"})
    row = await append_chunk(db, file_id, int(raw), request)
    return {"received": int(row.received or 0), "next_seq": int(row.next_seq or 0)}


@router.post("/admin/files/uploads/{file_id}/complete", tags=["admin"], summary="Завершить загрузку кусками")
async def api_upload_complete(file_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    row = complete_upload(db, file_id)
    _listed, total = list_files(db, None)
    return {"file": file_public(row), "total_bytes": total, "quota_bytes": quota_bytes()}


@router.get("/admin/files/{file_id}/download", tags=["admin"], summary="Скачать файл администратора")
def api_file_download(file_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    row = get_file(db, file_id)
    inline = request.query_params.get("inline") == "1" and file_kind(row.content_type, row.original_name) == "image"
    return _stream_file(
        row.id,
        int(row.size or 0),
        row.original_name,
        row.content_type or "application/octet-stream",
        inline=inline,
    )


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
    path, filename = zip_folder(db, folder_id)
    return _stream_path(path, filename, "application/zip")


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
    path, filename = zip_selection(db, _id_list(data.get("file_ids")), _id_list(data.get("folder_ids")))
    return _stream_path(path, filename, "application/zip")
