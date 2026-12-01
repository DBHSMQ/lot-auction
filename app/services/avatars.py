import hashlib
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from app.constants import AVATAR_MAX_BYTES, AVATAR_PX
from app.errors import validation_error
from app.services.images import sniff_image
from app.texts import AVATAR_SIZE, AVATAR_TYPE

_FONT = None


def _font(size: int):
    global _FONT
    if _FONT is None:
        for candidate in (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ):
            if Path(candidate).is_file():
                _FONT = candidate
                break
        else:
            _FONT = ""
    if not _FONT:
        return ImageFont.load_default()
    return ImageFont.truetype(_FONT, size)


def prepare_avatar(data: bytes) -> tuple[bytes, str]:
    if len(data) > AVATAR_MAX_BYTES:
        raise validation_error({"avatar": AVATAR_SIZE})
    if sniff_image(data) is None:
        raise validation_error({"avatar": AVATAR_TYPE})
    Image.MAX_IMAGE_PIXELS = 24_000_000
    try:
        image = ImageOps.exif_transpose(Image.open(BytesIO(data)))
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise validation_error({"avatar": AVATAR_TYPE}) from exc
    image = image.convert("RGB")
    side = min(image.size)
    left = (image.width - side) // 2
    top = (image.height - side) // 2
    image = image.crop((left, top, left + side, top + side))
    image = image.resize((AVATAR_PX, AVATAR_PX), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=85, optimize=True)
    return buffer.getvalue(), "image/jpeg"


def initials_jpeg(name: str, rgb: tuple[int, int, int]) -> bytes:
    image = Image.new("RGB", (AVATAR_PX, AVATAR_PX), rgb)
    draw = ImageDraw.Draw(image)
    parts = name.split()
    letters = (parts[0][:1] + (parts[1][:1] if len(parts) > 1 else "")).upper()
    font = _font(96)
    box = draw.textbbox((0, 0), letters, font=font)
    width = box[2] - box[0]
    height = box[3] - box[1]
    draw.text(((AVATAR_PX - width) / 2, (AVATAR_PX - height) / 2 - box[1]), letters, fill=(255, 255, 255), font=font)
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=85, optimize=True)
    return buffer.getvalue()


def avatar_etag(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:32]


async def read_avatar_upload(upload: object | None) -> bytes | None:
    if upload is None or not getattr(upload, "filename", None):
        return None
    reader = getattr(upload, "read", None)
    if reader is None:
        return None
    data = await reader(AVATAR_MAX_BYTES + 1)
    if not data:
        return None
    return data


def save_avatar(db, user, raw: bytes):
    blob, content_type = prepare_avatar(raw)
    user.avatar_bytes = blob
    user.avatar_content_type = content_type
    db.commit()
    db.refresh(user)
    return user


def delete_avatar(db, user):
    user.avatar_bytes = None
    user.avatar_content_type = None
    db.commit()
    db.refresh(user)
    return user
