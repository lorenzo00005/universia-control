"""Imágenes de las landings: validación por contenido real y limpieza de las que quedan sin usar."""
import secrets
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Landing

MAX_IMAGE_BYTES = 5 * 1024 * 1024


def upload_dir() -> Path:
    path = Path(get_settings().upload_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def detect_extension(data: bytes) -> str | None:
    """Devuelve la extensión según los primeros bytes (el nombre y el tipo que manda el navegador no se creen)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def save_image(landing_id: int, kind: str, data: bytes) -> str | None:
    ext = detect_extension(data)
    if ext is None:
        return None
    name = f"l{landing_id}-{kind}-{secrets.token_hex(6)}.{ext}"
    (upload_dir() / name).write_bytes(data)
    return f"/uploads/{name}"


def referenced_urls(db: Session) -> set[str]:
    urls: set[str] = set()
    for design in db.scalars(select(Landing.design)):
        for key in ("logo_url", "hero_url", "background_url"):
            value = (design or {}).get(key)
            if value:
                urls.add(value)
    return urls


def cleanup(db: Session, landing_id: int) -> None:
    """Borra los archivos de esta landing que ya no usa ningún diseño (ni el suyo ni el de una copia)."""
    keep = referenced_urls(db)
    for path in upload_dir().glob(f"l{landing_id}-*"):
        if f"/uploads/{path.name}" not in keep:
            path.unlink(missing_ok=True)
