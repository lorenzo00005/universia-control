"""Adjuntos de los chats (imágenes, audios, documentos).

WAHA baja cada adjunto al recibirlo pero borra su copia a los pocos minutos, así que el backend
la guarda apenas llega el webhook. Si eso falló (o el mensaje es anterior a esta función), se le
pide a WAHA que la vuelva a bajar de WhatsApp la primera vez que alguien la abre en el panel.
"""
import logging
import mimetypes
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal
from app.models import Message
from app.services.providers import ProviderError, get_provider

log = logging.getLogger("uvicorn.error")
MIME_RE = re.compile(r"^[a-z0-9.+-]+/[a-z0-9.+-]+$")


def media_dir() -> Path:
    path = Path(get_settings().media_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def clean_mimetype(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    mime = value.split(";")[0].strip().lower()
    return mime if MIME_RE.match(mime) and len(mime) <= 100 else None


# Tipos que el navegador puede mostrar sin riesgo; el resto se entrega como descarga (ej. HTML o SVG).
INLINE_TYPES = {
    "image/jpeg", "image/png", "image/gif", "image/webp",
    "video/mp4", "video/3gpp", "audio/ogg", "audio/mpeg", "audio/mp4", "audio/aac", "application/pdf",
}


def is_inline(mime: str | None) -> bool:
    return mime in INLINE_TYPES


def _extension(mime: str | None) -> str:
    if mime == "image/jpeg":
        return ".jpg"
    ext = mimetypes.guess_extension(mime or "") or ".bin"
    return ext if re.fullmatch(r"\.[a-z0-9]{1,8}", ext) else ".bin"


def file_path(message: Message) -> Path | None:
    if not message.media_file:
        return None
    path = media_dir() / Path(message.media_file).name
    return path if path.is_file() else None


def _fetch(message: Message, url: str | None, mimetype: str | None) -> bool:
    """Baja el adjunto de WAHA y lo deja en disco. Sin url, pide a WAHA que lo baje de nuevo."""
    conversation = message.conversation
    provider = get_provider(conversation.number)
    if not url:
        if not message.external_id:
            return False
        media = provider.message_media(conversation.number.session_name, conversation.contact.chat_id, message.external_id)
        if not media or not media.get("url"):
            return False
        url = media["url"]
        mimetype = clean_mimetype(media.get("mimetype")) or mimetype
    data = provider.download_file(url, get_settings().media_max_mb * 1024 * 1024)
    mimetype = mimetype or message.media_mimetype or "application/octet-stream"
    name = f"m{message.id}{_extension(mimetype)}"
    (media_dir() / name).write_bytes(data)
    message.media_file = name
    message.media_mimetype = mimetype
    return True


def ensure_file(db: Session, message: Message) -> Path | None:
    """Ruta del adjunto en disco; si no está, intenta conseguirlo de WAHA en el momento."""
    path = file_path(message)
    if path or not message.has_media:
        return path
    try:
        if _fetch(message, None, message.media_mimetype):
            db.commit()
            return file_path(message)
    except ProviderError as exc:
        log.warning("No se pudo recuperar el adjunto del mensaje %s: %s", message.id, exc)
    return None


def pending_download(db: Session, body: dict) -> tuple[int, str, str | None] | None:
    """Si el webhook trae un adjunto ya bajado por WAHA, devuelve (id del mensaje, url, tipo) para guardarlo."""
    if body.get("event") != "message.any":
        return None
    payload = body.get("payload") or {}
    media = payload.get("media") or {}
    if not payload.get("hasMedia") or not isinstance(media, dict) or not media.get("url"):
        return None
    message = db.scalar(select(Message).where(Message.external_id == payload.get("id")))
    if message is None or message.media_file:
        return None
    return message.id, media["url"], clean_mimetype(media.get("mimetype"))


def download(message_id: int, url: str, mimetype: str | None) -> None:
    """Tarea en segundo plano: guarda el adjunto antes de que WAHA lo borre."""
    with SessionLocal() as db:
        message = db.get(Message, message_id)
        if message is None or message.media_file:
            return
        try:
            if _fetch(message, url, mimetype):
                db.commit()
        except ProviderError as exc:
            log.warning("No se pudo guardar el adjunto del mensaje %s: %s", message_id, exc)
