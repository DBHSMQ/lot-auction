import struct
import uuid
import zlib
from pathlib import Path

from app.config import get_settings
from app.constants import IMAGE_MAX_BYTES
from app.errors import validation_error
from app.texts import IMAGE_SIZE, IMAGE_TYPE

EXT_BY_TYPE = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}


def sniff_image(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def solid_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """Маленький PNG без внешних библиотек: им пользуются сиды и тесты."""

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


async def read_upload(upload: object | None) -> tuple[bytes, str] | None:
    if upload is None or not getattr(upload, "filename", None):
        return None
    reader = getattr(upload, "read", None)
    if reader is None:
        return None
    data = await reader(IMAGE_MAX_BYTES + 1)
    if not data:
        return None
    if len(data) > IMAGE_MAX_BYTES:
        raise validation_error({"image": IMAGE_SIZE})
    kind = sniff_image(data)
    if kind is None:
        raise validation_error({"image": IMAGE_TYPE})
    return data, kind


def upload_root() -> Path:
    root = Path(get_settings().upload_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root


def write_image_bytes(data: bytes, content_type: str) -> tuple[str, int]:
    name = f"{uuid.uuid4().hex}.{EXT_BY_TYPE[content_type]}"
    path = upload_root() / name
    path.write_bytes(data)
    return name, len(data)


def remove_stored(name: str | None) -> None:
    if not name or "/" in name or ".." in name:
        return
    path = upload_root() / name
    if path.is_file():
        path.unlink()


def clear_upload_dir() -> None:
    root = Path(get_settings().upload_dir)
    if not root.exists():
        return
    for path in root.iterdir():
        if path.is_file():
            path.unlink()


def resolve_media(name: str) -> Path | None:
    if not name or "/" in name or ".." in name or "\\" in name:
        return None
    root = upload_root().resolve()
    path = (root / name).resolve()
    if path.parent != root or not path.is_file():
        return None
    return path
