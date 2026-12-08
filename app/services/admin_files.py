"""Файлы администратора: байты в Postgres, квота, чтобы диск базы не забился."""

import hashlib
import mimetypes
from pathlib import Path
from urllib.parse import quote

from sqlalchemy.orm import Session, defer

from app import clock, texts
from app.config import get_settings
from app.errors import BusinessError, validation_error
from app.formatting import format_bytes, format_dt, isoformat
from app.models import AdminFile, User
from app.security import normalize_text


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


def content_disposition(filename: str) -> str:
    """RFC 5987: ASCII-имя и filename* для кириллицы. Заголовок остаётся ASCII."""

    cleaned = clean_filename(filename).replace('"', "").replace("\\", "_")
    ascii_name = cleaned.encode("ascii", "ignore").decode("ascii").strip() or "file"
    encoded = quote(cleaned, safe="")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"


def _too_large() -> BusinessError:
    limit = format_bytes(max_file_bytes())
    return BusinessError(413, "file_too_large", f"Файл больше допустимого размера ({limit}).")


def _over_quota(used: int) -> BusinessError:
    detail = (
        f"Не хватает места: занято {format_bytes(used)} из {format_bytes(quota_bytes())}. "
        "Загрузка отклонена, чтобы база не переполнилась."
    )
    return BusinessError(413, "storage_quota", detail)


def file_public(row: AdminFile) -> dict:
    return {
        "id": row.id,
        "original_name": row.original_name,
        "content_type": row.content_type,
        "size": row.size,
        "size_label": format_bytes(row.size),
        "sha256": row.sha256,
        "kind": file_kind(row.content_type, row.original_name),
        "uploaded_at": isoformat(row.uploaded_at),
        "uploaded_at_display": format_dt(row.uploaded_at),
        "uploaded_by": row.uploaded_by,
        "download_url": f"/api/admin/files/{row.id}/download",
    }


def list_files(db: Session, query: object) -> tuple[list[AdminFile], int]:
    text = "" if query is None else str(query).strip()
    if len(text) > 100:
        raise validation_error({"q": texts.SEARCH_TOO_LONG})
    rows = (
        db.query(AdminFile)
        .options(defer(AdminFile.data))
        .order_by(AdminFile.uploaded_at.desc(), AdminFile.id.desc())
        .all()
    )
    total = sum(int(row.size or 0) for row in rows)
    if text:
        needle = normalize_text(text)
        rows = [row for row in rows if needle in normalize_text(row.original_name)]
    return rows, total


def get_file(db: Session, file_id: int) -> AdminFile:
    row = db.get(AdminFile, file_id)
    if row is None:
        raise BusinessError(404, "not_found", texts.FILE_NOT_FOUND)
    return row


async def store_uploads(db: Session, user: User, uploads: list) -> list[AdminFile]:
    limit = max_file_bytes()
    prepared: list[tuple[str, str, bytes]] = []
    running = used_bytes(db)
    ceiling = quota_bytes()
    for upload in uploads:
        filename = getattr(upload, "filename", None)
        if not filename:
            continue
        reader = getattr(upload, "read", None)
        if reader is None:
            continue
        data = await reader(limit + 1)
        if data is None:
            data = b""
        if not isinstance(data, (bytes, bytearray)):
            data = bytes(data)
        data = bytes(data)
        if len(data) > limit:
            raise _too_large()
        if running + len(data) > ceiling:
            raise _over_quota(running)
        name = clean_filename(filename)
        prepared.append((name, content_type_for(upload, name), data))
        running += len(data)
    if not prepared:
        raise validation_error({"files": texts.FILE_REQUIRED})
    moment = clock.now()
    rows: list[AdminFile] = []
    for name, ctype, data in prepared:
        row = AdminFile(
            original_name=name,
            content_type=ctype,
            size=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            uploaded_at=moment,
            uploaded_by=user.id,
            data=data,
        )
        db.add(row)
        rows.append(row)
    db.commit()
    for row in rows:
        db.refresh(row)
    return rows


def delete_file(db: Session, file_id: int) -> None:
    row = get_file(db, file_id)
    db.delete(row)
    db.commit()


def file_bytes(row: AdminFile) -> bytes:
    blob = row.data
    if isinstance(blob, (bytes, bytearray)):
        return bytes(blob)
    return bytes(blob or b"")
