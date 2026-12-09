"""Файлы и папки администратора. Байты в Postgres, корень — пустой folder_id.

Одинаковые имена в одной папке запрещены: ответ 409, без автоматического «имя (1)».
Файлы и папки проверяются отдельно, поэтому файл и папка могут называться одинаково.
"""

import hashlib
import mimetypes
import os
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote

from sqlalchemy.orm import Session

from app import clock, texts
from app.config import get_settings
from app.errors import BusinessError, validation_error
from app.formatting import format_bytes, format_bytes_ru, format_dt, isoformat
from app.models import AdminFile, AdminFileChunk, AdminFolder, User
from app.security import normalize_text

MISSING = object()
ROOT_NAME = "Мои файлы"
CHUNK_BYTES = 4 * 1024 * 1024


def max_file_bytes() -> int:
    return max(0, int(get_settings().max_upload_mb)) * 1024 * 1024


def quota_bytes() -> int:
    return max(0, int(get_settings().max_total_storage_mb)) * 1024 * 1024


def used_bytes(db: Session) -> int:
    total = 0
    for (size,) in db.query(AdminFile.size).all():
        total += int(size or 0)
    return total


def clean_filename(raw: object) -> str:
    name = Path(str(raw or "")).name.replace("\x00", "").replace("\r", "").replace("\n", "").strip()
    if name in {"", ".", ".."}:
        return "file"
    return name[:255]


def validate_name(raw: object) -> str:
    if raw is None:
        raise validation_error({"name": texts.NAME_INVALID})
    name = str(raw).strip()
    if not name or len(name) > 255 or "/" in name or "\\" in name or "\x00" in name or name in {".", ".."}:
        raise validation_error({"name": texts.NAME_INVALID})
    return name


def content_type_for(upload: object, filename: str) -> str:
    raw = str(getattr(upload, "content_type", "") or "").split(";", 1)[0].strip().lower()
    if not raw or raw == "application/octet-stream":
        guessed, _encoding = mimetypes.guess_type(filename)
        raw = (guessed or "application/octet-stream").lower()
    if len(raw) > 127 or " " in raw or "/" not in raw:
        return "application/octet-stream"
    return raw


def file_kind(content_type: str, name: str) -> str:
    ctype = (content_type or "").lower()
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ctype.startswith("image/") or ext in {"png", "jpg", "jpeg", "gif", "webp", "svg"}:
        return "image"
    if ctype.startswith("video/") or ext in {"mp4", "webm", "mov"}:
        return "video"
    if ctype.startswith("audio/") or ext in {"mp3", "wav", "ogg"}:
        return "audio"
    if "pdf" in ctype or ext == "pdf":
        return "pdf"
    if ctype.startswith("text/") or ext in {"txt", "csv", "md", "json", "xml"}:
        return "text"
    if "zip" in ctype or ext in {"zip", "gz", "tgz", "tar", "7z", "rar"}:
        return "archive"
    return "file"


def content_disposition(filename: str, *, inline: bool = False) -> str:
    """RFC 5987: ASCII-имя и filename* для кириллицы. Заголовок остаётся ASCII."""

    cleaned = clean_filename(filename).replace('"', "").replace("\\", "_")
    ascii_name = cleaned.encode("ascii", "ignore").decode("ascii").strip() or "file"
    encoded = quote(cleaned, safe="")
    kind = "inline" if inline else "attachment"
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"


def _too_large() -> BusinessError:
    limit = format_bytes_ru(max_file_bytes())
    return BusinessError(413, "file_too_large", f"Файл больше допустимого размера ({limit}).")


def _over_quota(used: int) -> BusinessError:
    detail = (
        f"Не хватает места: занято {format_bytes(used)} из {format_bytes(quota_bytes())}. "
        "Загрузка отклонена, чтобы база не переполнилась."
    )
    return BusinessError(413, "storage_quota", detail)


def _name_taken(kind: str) -> BusinessError:
    message = texts.NAME_TAKEN_FOLDER if kind == "folder" else texts.NAME_TAKEN_FILE
    return BusinessError(409, "name_taken", message, {"name": message})


def coerce_folder_id(raw: object) -> int | None:
    if raw is None or raw == "" or raw == "root":
        return None
    if isinstance(raw, bool) or (isinstance(raw, int) and raw < 1):
        raise BusinessError(404, "not_found", texts.FOLDER_NOT_FOUND)
    if isinstance(raw, int):
        return raw
    text = str(raw).strip()
    if text.isdigit():
        value = int(text)
        if value < 1:
            raise BusinessError(404, "not_found", texts.FOLDER_NOT_FOUND)
        return value
    raise validation_error({"folder_id": "Укажите папку"})


def parse_sort(raw: object) -> str:
    value = "" if raw is None else str(raw).strip().lower()
    if value in {"name", "date", "size"}:
        return value
    return "name"


def get_folder(db: Session, folder_id: int) -> AdminFolder:
    row = db.get(AdminFolder, folder_id)
    if row is None:
        raise BusinessError(404, "not_found", texts.FOLDER_NOT_FOUND)
    return row


def get_file(db: Session, file_id: int, *, ready_only: bool = True) -> AdminFile:
    row = db.get(AdminFile, file_id)
    if row is None or (ready_only and not row.ready):
        raise BusinessError(404, "not_found", texts.FILE_NOT_FOUND)
    return row


def _folders(db: Session) -> list[AdminFolder]:
    return db.query(AdminFolder).order_by(AdminFolder.id.asc()).all()


def _files_meta(db: Session) -> list[AdminFile]:
    return db.query(AdminFile).filter(AdminFile.ready.is_(True)).all()


def _children_index(folders: list[AdminFolder]) -> dict[int | None, list[AdminFolder]]:
    grouped: dict[int | None, list[AdminFolder]] = {}
    for folder in folders:
        grouped.setdefault(folder.parent_id, []).append(folder)
    return grouped


def _files_index(files: list[AdminFile]) -> dict[int | None, list[AdminFile]]:
    grouped: dict[int | None, list[AdminFile]] = {}
    for row in files:
        grouped.setdefault(row.folder_id, []).append(row)
    return grouped


def descendant_ids(folders: list[AdminFolder], folder_id: int) -> set[int]:
    grouped = _children_index(folders)
    seen: set[int] = set()
    stack = [folder_id]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(child.id for child in grouped.get(current, []))
    return seen


def is_descendant(db: Session, ancestor_id: int, node_id: int | None) -> bool:
    if node_id is None:
        return False
    return node_id in descendant_ids(_folders(db), ancestor_id)


def folder_path(folders: list[AdminFolder], folder_id: int | None) -> str:
    by_id = {row.id: row for row in folders}
    parts: list[str] = []
    current = folder_id
    seen: set[int] = set()
    while current is not None and current not in seen:
        seen.add(current)
        folder = by_id.get(current)
        if folder is None:
            break
        parts.append(folder.name)
        current = folder.parent_id
    parts.reverse()
    if not parts:
        return ROOT_NAME
    return ROOT_NAME + " / " + " / ".join(parts)


def breadcrumbs(folders: list[AdminFolder], folder_id: int | None) -> list[dict]:
    by_id = {row.id: row for row in folders}
    chain: list[AdminFolder] = []
    current = folder_id
    seen: set[int] = set()
    while current is not None and current not in seen:
        seen.add(current)
        folder = by_id.get(current)
        if folder is None:
            break
        chain.append(folder)
        current = folder.parent_id
    chain.reverse()
    crumbs = [{"id": None, "name": ROOT_NAME, "href": "/admin/files"}]
    for folder in chain:
        crumbs.append({"id": folder.id, "name": folder.name, "href": f"/admin/files/f/{folder.id}"})
    return crumbs


def _stats(folder_id: int, folders: list[AdminFolder], files: list[AdminFile]) -> tuple[int, int, int]:
    ids = descendant_ids(folders, folder_id)
    total = 0
    count = 0
    for row in files:
        if row.folder_id in ids:
            total += int(row.size or 0)
            count += 1
    return total, count, len(ids) - 1


def _sort_key_name(value: str) -> str:
    return value.casefold()


def _sorted_folders(rows: list[AdminFolder], files: list[AdminFile], folders: list[AdminFolder], sort: str) -> list[AdminFolder]:
    if sort == "date":
        return sorted(rows, key=lambda row: (row.created_at, row.id), reverse=True)
    if sort == "size":
        return sorted(rows, key=lambda row: (_stats(row.id, folders, files)[0], row.id), reverse=True)
    return sorted(rows, key=lambda row: (_sort_key_name(row.name), row.id))


def _sorted_files(rows: list[AdminFile], sort: str) -> list[AdminFile]:
    if sort == "date":
        return sorted(rows, key=lambda row: (row.uploaded_at, row.id), reverse=True)
    if sort == "size":
        return sorted(rows, key=lambda row: (int(row.size or 0), row.id), reverse=True)
    return sorted(rows, key=lambda row: (_sort_key_name(row.original_name), row.id))


def file_public(row: AdminFile, path: str | None = None) -> dict:
    payload = {
        "id": row.id,
        "original_name": row.original_name,
        "content_type": row.content_type,
        "size": int(row.size or 0),
        "size_label": format_bytes(int(row.size or 0)),
        "sha256": row.sha256,
        "kind": file_kind(row.content_type, row.original_name),
        "uploaded_at": isoformat(row.uploaded_at),
        "uploaded_at_display": format_dt(row.uploaded_at),
        "uploaded_by": row.uploaded_by,
        "folder_id": row.folder_id,
        "download_url": f"/api/admin/files/{row.id}/download",
    }
    if path is not None:
        payload["path"] = path
    return payload


def folder_public(row: AdminFolder, folders: list[AdminFolder], files: list[AdminFile]) -> dict:
    total, file_count, folder_count = _stats(row.id, folders, files)
    return {
        "id": row.id,
        "name": row.name,
        "parent_id": row.parent_id,
        "created_at": isoformat(row.created_at),
        "created_at_display": format_dt(row.created_at),
        "created_by": row.created_by,
        "size": total,
        "size_label": format_bytes(total),
        "files_count": file_count,
        "folders_count": folder_count,
        "path": folder_path(folders, row.id),
        "href": f"/admin/files/f/{row.id}",
    }


def _same_parent(column, parent_id: int | None):  # noqa: ANN001
    if parent_id is None:
        return column.is_(None)
    return column == parent_id


def file_name_taken(db: Session, folder_id: int | None, name: str, exclude_id: int | None = None) -> bool:
    stmt = db.query(AdminFile).filter(AdminFile.original_name == name, _same_parent(AdminFile.folder_id, folder_id))
    if exclude_id is not None:
        stmt = stmt.filter(AdminFile.id != exclude_id)
    return stmt.first() is not None


def folder_name_taken(db: Session, parent_id: int | None, name: str, exclude_id: int | None = None) -> bool:
    stmt = db.query(AdminFolder).filter(AdminFolder.name == name, _same_parent(AdminFolder.parent_id, parent_id))
    if exclude_id is not None:
        stmt = stmt.filter(AdminFolder.id != exclude_id)
    return stmt.first() is not None


def list_files(db: Session, query: object) -> tuple[list[AdminFile], int]:
    text = "" if query is None else str(query).strip()
    if len(text) > 100:
        raise validation_error({"q": texts.SEARCH_TOO_LONG})
    rows = _files_meta(db)
    total = sum(int(row.size or 0) for row in rows)
    if text:
        needle = normalize_text(text)
        rows = [row for row in rows if needle in normalize_text(row.original_name)]
    rows = sorted(rows, key=lambda row: (_sort_key_name(row.original_name), row.id))
    return rows, total


def files_payload(db: Session, rows: list[AdminFile]) -> list[dict]:
    folders = _folders(db)
    return [file_public(row, folder_path(folders, row.folder_id)) for row in rows]


def create_folder(db: Session, user: User, name: object, parent_id: int | None) -> AdminFolder:
    cleaned = validate_name(name)
    if parent_id is not None:
        get_folder(db, parent_id)
    if folder_name_taken(db, parent_id, cleaned):
        raise _name_taken("folder")
    folder = AdminFolder(name=cleaned, parent_id=parent_id, created_at=clock.now(), created_by=user.id)
    db.add(folder)
    db.commit()
    db.refresh(folder)
    return folder


def update_folder(db: Session, folder_id: int, name: object = MISSING, parent_id: object = MISSING) -> AdminFolder:
    folder = get_folder(db, folder_id)
    new_name = folder.name if name is MISSING else validate_name(name)
    new_parent = folder.parent_id if parent_id is MISSING else parent_id
    if new_parent is not None:
        get_folder(db, new_parent)
        if new_parent == folder.id or is_descendant(db, folder.id, new_parent):
            raise BusinessError(400, "folder_cycle", texts.FOLDER_CYCLE)
    if folder_name_taken(db, new_parent, new_name, exclude_id=folder.id):
        raise _name_taken("folder")
    folder.name = new_name
    folder.parent_id = new_parent
    db.commit()
    db.refresh(folder)
    return folder


def update_file(db: Session, file_id: int, name: object = MISSING, folder_id: object = MISSING) -> AdminFile:
    row = get_file(db, file_id)
    new_name = row.original_name if name is MISSING else validate_name(name)
    new_folder = row.folder_id if folder_id is MISSING else folder_id
    if new_folder is not None:
        get_folder(db, new_folder)
    if file_name_taken(db, new_folder, new_name, exclude_id=row.id):
        raise _name_taken("file")
    row.original_name = new_name
    row.folder_id = new_folder
    db.commit()
    db.refresh(row)
    return row


def move_items(db: Session, file_ids: list[int], folder_ids: list[int], target_id: int | None) -> dict:
    if target_id is not None:
        get_folder(db, target_id)
    files = [get_file(db, file_id) for file_id in file_ids]
    folders = [get_folder(db, folder_id) for folder_id in folder_ids]
    for folder in folders:
        if target_id is not None and (target_id == folder.id or is_descendant(db, folder.id, target_id)):
            raise BusinessError(400, "folder_cycle", texts.FOLDER_CYCLE)
    file_names = [row.original_name for row in files]
    folder_names = [row.name for row in folders]
    if len(file_names) != len(set(file_names)) or len(folder_names) != len(set(folder_names)):
        raise _name_taken("file" if len(file_names) != len(set(file_names)) else "folder")
    moving_files = {row.id for row in files}
    moving_folders = {row.id for row in folders}
    for row in files:
        if file_name_taken(db, target_id, row.original_name, exclude_id=row.id if row.folder_id == target_id else None):
            if row.folder_id != target_id or row.id not in moving_files:
                raise _name_taken("file")
    for row in folders:
        if folder_name_taken(db, target_id, row.name, exclude_id=row.id if row.parent_id == target_id else None):
            if row.parent_id != target_id or row.id not in moving_folders:
                raise _name_taken("folder")
    for row in files:
        row.folder_id = target_id
    for row in folders:
        row.parent_id = target_id
    db.commit()
    return {"ok": True, "files": len(files), "folders": len(folders)}


def drop_chunks(db: Session, file_id: int) -> None:
    db.query(AdminFileChunk).filter(AdminFileChunk.file_id == file_id).delete(synchronize_session=False)


def delete_file(db: Session, file_id: int) -> None:
    row = get_file(db, file_id, ready_only=False)
    drop_chunks(db, row.id)
    db.delete(row)
    db.commit()


def delete_folder(db: Session, folder_id: int) -> dict:
    folder = get_folder(db, folder_id)
    folders = _folders(db)
    ids = descendant_ids(folders, folder.id)
    files = db.query(AdminFile).filter(AdminFile.folder_id.in_(ids)).all()
    deleted_files = len(files)
    for row in files:
        drop_chunks(db, row.id)
        db.delete(row)
    doomed = [item for item in folders if item.id in ids]
    doomed.sort(key=lambda item: len(descendant_ids(folders, item.id)))
    for item in doomed:
        db.delete(item)
    db.commit()
    return {"ok": True, "deleted_files": deleted_files, "deleted_folders": len(ids)}


def folder_tree(db: Session) -> list[dict]:
    folders = _folders(db)
    grouped = _children_index(folders)

    def walk(parent_id: int | None, depth: int) -> list[dict]:
        rows = sorted(grouped.get(parent_id, []), key=lambda row: (_sort_key_name(row.name), row.id))
        result: list[dict] = []
        for row in rows:
            result.append({"id": row.id, "name": row.name, "depth": depth, "parent_id": row.parent_id})
            result.extend(walk(row.id, depth + 1))
        return result

    return walk(None, 1)


def browser_state(db: Session, folder_id: int | None, query: object, sort: object) -> dict:
    text = "" if query is None else str(query).strip()
    if len(text) > 100:
        raise validation_error({"q": texts.SEARCH_TOO_LONG})
    chosen = parse_sort(sort)
    folders = _folders(db)
    files = _files_meta(db)
    current = None
    if folder_id is not None:
        current = get_folder(db, folder_id)
    if text:
        needle = normalize_text(text)
        found_folders = [row for row in folders if needle in normalize_text(row.name)]
        found_files = [row for row in files if needle in normalize_text(row.original_name)]
        folder_rows = _sorted_folders(found_folders, files, folders, chosen)
        file_rows = _sorted_files(found_files, chosen)
    else:
        folder_rows = _sorted_folders(
            [row for row in folders if row.parent_id == folder_id],
            files,
            folders,
            chosen,
        )
        file_rows = _sorted_files([row for row in files if row.folder_id == folder_id], chosen)
    if current is not None and not text:
        shown_size, shown_files, shown_folders = _stats(current.id, folders, files)
    else:
        shown_size = sum(int(row.size or 0) for row in file_rows)
        shown_files = len(file_rows)
        shown_folders = len(folder_rows)
    return {
        "breadcrumbs": breadcrumbs(folders, None if text else folder_id),
        "folders": [folder_public(row, folders, files) for row in folder_rows],
        "files": [file_public(row, folder_path(folders, row.folder_id) if text else None) for row in file_rows],
        "query": text,
        "sort": chosen,
        "searching": bool(text),
        "current_id": None if current is None else current.id,
        "current_name": ROOT_NAME if current is None else current.name,
        "tree": folder_tree(db),
        "summary": f"{shown_files} файлов, {shown_folders} папок, {format_bytes(shown_size)}",
        "total_bytes": used_bytes(db),
        "quota_bytes": quota_bytes(),
    }


def split_relative(raw: object) -> list[str]:
    text = str(raw or "").replace("\\", "/").strip()
    if not text:
        raise validation_error({"paths": texts.NAME_INVALID})
    parts = [part for part in text.split("/") if part not in {"", "."}]
    if not parts or any(part == ".." for part in parts):
        raise validation_error({"paths": texts.NAME_INVALID})
    return [validate_name(part) for part in parts]


def ensure_folder(db: Session, parent_id: int | None, name: str, user: User) -> AdminFolder:
    existing = (
        db.query(AdminFolder)
        .filter(AdminFolder.name == name, _same_parent(AdminFolder.parent_id, parent_id))
        .one_or_none()
    )
    if existing is not None:
        return existing
    folder = AdminFolder(name=name, parent_id=parent_id, created_at=clock.now(), created_by=user.id)
    db.add(folder)
    db.flush()
    return folder


def _as_bytes(value: object) -> bytes:
    if value is None:
        return b""
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    return bytes(value)


def release_incomplete(db: Session, folder_id: int | None, name: str) -> int:
    row = (
        db.query(AdminFile)
        .filter(
            AdminFile.original_name == name,
            _same_parent(AdminFile.folder_id, folder_id),
            AdminFile.ready.is_(False),
        )
        .one_or_none()
    )
    if row is None:
        return 0
    freed = int(row.size or 0)
    drop_chunks(db, row.id)
    db.delete(row)
    db.flush()
    return freed


def iter_file_chunks(db: Session, file_id: int):
    seq = 0
    while True:
        chunk = (
            db.query(AdminFileChunk)
            .filter(AdminFileChunk.file_id == file_id, AdminFileChunk.seq == seq)
            .one_or_none()
        )
        if chunk is None:
            return
        piece = _as_bytes(chunk.data)
        db.expunge(chunk)
        yield piece
        seq += 1


def write_stream(db: Session, user: User, parent: int | None, name: str, ctype: str, stream, size: int) -> AdminFile:
    row = AdminFile(
        original_name=name,
        content_type=ctype,
        size=size,
        sha256="",
        uploaded_at=clock.now(),
        uploaded_by=user.id,
        folder_id=parent,
        ready=True,
        received=size,
        next_seq=0,
    )
    db.add(row)
    db.flush()
    digest = hashlib.sha256()
    seq = 0
    while True:
        piece = _as_bytes(stream.read(CHUNK_BYTES))
        if not piece:
            break
        digest.update(piece)
        chunk = AdminFileChunk(file_id=row.id, seq=seq, data=piece)
        db.add(chunk)
        db.flush()
        db.expunge(chunk)
        seq += 1
        del piece
    row.sha256 = digest.hexdigest()
    row.next_seq = seq
    return row


async def _spool_upload(upload, limit: int):
    spool = tempfile.SpooledTemporaryFile(max_size=CHUNK_BYTES)
    total = 0
    try:
        while True:
            piece = _as_bytes(await upload.read(CHUNK_BYTES))
            if not piece:
                break
            total += len(piece)
            if total > limit:
                raise _too_large()
            spool.write(piece)
            del piece
    except Exception:
        spool.close()
        raise
    spool.seek(0)
    return spool, total


async def store_uploads(
    db: Session,
    user: User,
    uploads: list,
    folder_id: int | None = None,
    paths: list | None = None,
) -> list[AdminFile]:
    if folder_id is not None:
        get_folder(db, folder_id)
    limit = max_file_bytes()
    usable = []
    for upload in uploads:
        filename = getattr(upload, "filename", None)
        if not filename:
            continue
        if getattr(upload, "read", None) is None:
            continue
        usable.append(upload)
    path_values = list(paths or [])
    staged: list[dict] = []
    try:
        for index, upload in enumerate(usable):
            filename = str(getattr(upload, "filename", "") or "")
            spool, total = await _spool_upload(upload, limit)
            if paths is None:
                relative = clean_filename(filename)
            elif index < len(path_values) and str(path_values[index]).strip():
                relative = str(path_values[index])
            else:
                relative = clean_filename(filename)
            staged.append(
                {
                    "spool": spool,
                    "size": total,
                    "relative": relative,
                    "type": content_type_for(upload, Path(relative).name),
                }
            )
        if not staged:
            raise validation_error({"files": texts.FILE_REQUIRED})
        ceiling = quota_bytes()
        rows: list[AdminFile] = []
        seen: set[tuple[int | None, str]] = set()
        try:
            running = used_bytes(db)
            for item in staged:
                segments = split_relative(item["relative"])
                parent = folder_id
                for segment in segments[:-1]:
                    parent = ensure_folder(db, parent, segment, user).id
                name = segments[-1]
                running -= release_incomplete(db, parent, name)
                if (parent, name) in seen or file_name_taken(db, parent, name):
                    raise _name_taken("file")
                if running + item["size"] > ceiling:
                    raise _over_quota(running)
                seen.add((parent, name))
                rows.append(write_stream(db, user, parent, name, item["type"], item["spool"], item["size"]))
                running += item["size"]
            db.commit()
        except Exception:
            db.rollback()
            raise
        for row in rows:
            db.refresh(row)
        return rows
    finally:
        for item in staged:
            item["spool"].close()


def begin_upload(
    db: Session,
    user: User,
    *,
    name: object,
    path: object,
    folder_id: int | None,
    size: object,
    content_type: object,
) -> AdminFile:
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise validation_error({"size": "Укажите размер файла"})
    if size > max_file_bytes():
        raise _too_large()
    if folder_id is not None:
        get_folder(db, folder_id)
    relative = path if isinstance(path, str) and path.strip() else name
    segments = split_relative(relative)
    parent = folder_id
    try:
        for segment in segments[:-1]:
            parent = ensure_folder(db, parent, segment, user).id
        final_name = segments[-1]
        release_incomplete(db, parent, final_name)
        if file_name_taken(db, parent, final_name):
            raise _name_taken("file")
        used = used_bytes(db)
        if used + size > quota_bytes():
            raise _over_quota(used)
        raw_type = content_type if isinstance(content_type, str) else ""
        row = AdminFile(
            original_name=final_name,
            content_type=content_type_for(type("Upload", (), {"content_type": raw_type})(), final_name),
            size=size,
            sha256="",
            uploaded_at=clock.now(),
            uploaded_by=user.id,
            folder_id=parent,
            ready=False,
            received=0,
            next_seq=0,
        )
        db.add(row)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


async def read_capped(request, limit: int) -> bytes:
    total = 0
    parts: list[bytes] = []
    async for block in request.stream():
        piece = _as_bytes(block)
        total += len(piece)
        if total > limit:
            raise _too_large()
        parts.append(piece)
    return b"".join(parts)


async def append_chunk(db: Session, file_id: int, seq: int, request) -> AdminFile:
    row = get_file(db, file_id, ready_only=False)
    if row.ready:
        raise BusinessError(409, "upload_closed", "Загрузка уже завершена")
    if seq != int(row.next_seq or 0):
        raise BusinessError(409, "chunk_order", "Кусок файла пришёл не по порядку")
    blob = await read_capped(request, CHUNK_BYTES)
    if not blob:
        raise validation_error({"chunk": "Пустой кусок"})
    if int(row.received or 0) + len(blob) > int(row.size or 0):
        raise _too_large()
    chunk = AdminFileChunk(file_id=row.id, seq=seq, data=blob)
    db.add(chunk)
    db.flush()
    db.expunge(chunk)
    row.received = int(row.received or 0) + len(blob)
    row.next_seq = seq + 1
    db.commit()
    db.refresh(row)
    del blob
    return row


def complete_upload(db: Session, file_id: int) -> AdminFile:
    row = get_file(db, file_id, ready_only=False)
    if row.ready:
        return row
    if int(row.received or 0) != int(row.size or 0):
        raise BusinessError(400, "incomplete", "Файл загружен не полностью")
    digest = hashlib.sha256()
    for piece in iter_file_chunks(db, row.id):
        digest.update(piece)
    row.sha256 = digest.hexdigest()
    row.ready = True
    db.commit()
    db.refresh(row)
    return row


def _zip_info(name: str, directory: bool = False) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name if not directory else name.rstrip("/") + "/")
    info.flag_bits |= 0x800
    info.compress_type = zipfile.ZIP_DEFLATED
    info.date_time = clock.now().timetuple()[:6]
    if directory:
        info.external_attr = 0o40755 << 16
        info.compress_type = zipfile.ZIP_STORED
    return info


def _write_member(db: Session, archive: zipfile.ZipFile, row: AdminFile, arcname: str) -> None:
    info = _zip_info(arcname)
    with archive.open(info, "w") as dest:
        for piece in iter_file_chunks(db, row.id):
            dest.write(piece)


def _add_folder_zip(db: Session, archive: zipfile.ZipFile, folder: AdminFolder, prefix: str) -> None:
    archive.writestr(_zip_info(prefix, directory=True), b"")
    children = (
        db.query(AdminFolder)
        .filter(AdminFolder.parent_id == folder.id)
        .order_by(AdminFolder.name.asc(), AdminFolder.id.asc())
        .all()
    )
    for child in children:
        _add_folder_zip(db, archive, child, prefix + "/" + child.name)
    files = (
        db.query(AdminFile)
        .filter(AdminFile.folder_id == folder.id, AdminFile.ready.is_(True))
        .order_by(AdminFile.original_name.asc(), AdminFile.id.asc())
        .all()
    )
    for row in files:
        _write_member(db, archive, row, prefix + "/" + row.original_name)


def _zip_path() -> str:
    handle = tempfile.NamedTemporaryFile(prefix="lot-zip-", suffix=".zip", delete=False)
    path = handle.name
    handle.close()
    return path


def zip_folder(db: Session, folder_id: int) -> tuple[str, str]:
    folder = get_folder(db, folder_id)
    path = _zip_path()
    try:
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            _add_folder_zip(db, archive, folder, folder.name)
    except Exception:
        os.unlink(path)
        raise
    filename = folder.name if folder.name.lower().endswith(".zip") else folder.name + ".zip"
    return path, filename


def zip_selection(db: Session, file_ids: list[int], folder_ids: list[int]) -> tuple[str, str]:
    if not file_ids and not folder_ids:
        raise validation_error({"items": "Выберите файлы или папки"})
    path = _zip_path()
    try:
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            for folder_id in folder_ids:
                folder = get_folder(db, folder_id)
                _add_folder_zip(db, archive, folder, folder.name)
            for file_id in file_ids:
                row = get_file(db, file_id)
                _write_member(db, archive, row, row.original_name)
    except Exception:
        os.unlink(path)
        raise
    return path, "files.zip"
