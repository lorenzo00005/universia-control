import hmac
import logging

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import require_admin
from app.models import User
from app.services import bot, media_store, webhook_log
from app.services.hub import hub
from app.services.ingest import ingest_waha_event

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
log = logging.getLogger("uvicorn.error")


async def _run_bot(message_id: int) -> None:
    """Después de responderle a WAHA: la clasificación con IA puede tardar unos segundos."""
    try:
        events = await run_in_threadpool(bot.handle_incoming, message_id)
    except Exception:
        log.exception("Bot: error procesando el mensaje %s", message_id)
        return
    for event in events:
        await hub.broadcast(event)


@router.post("/waha/{secret}", status_code=status.HTTP_200_OK)
def waha_webhook(
    secret: str,
    background: BackgroundTasks,
    body: dict = Body(...),
    db: Session = Depends(get_db),
):
    if not hmac.compare_digest(secret, get_settings().webhook_secret):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Secreto inválido")
    log.info("webhook WAHA event=%s session=%s", body.get("event"), body.get("session"))
    try:
        event = ingest_waha_event(db, body)
    except Exception as exc:  # un payload raro no debe tirar abajo la entrega ni disparar reintentos
        db.rollback()
        log.exception("Error procesando webhook de WAHA")
        webhook_log.record(body, ok=False, error=f"{type(exc).__name__}: {exc}")
        return {"ok": False}
    webhook_log.record(body, ok=True)
    try:
        job = media_store.pending_download(db, body)
    except Exception:
        log.exception("Error revisando el adjunto del webhook")
        job = None
    if job:
        background.add_task(media_store.download, *job)  # antes de que WAHA borre su copia
    if event:
        background.add_task(hub.broadcast, event)
        if event["type"] == "message" and event["message"]["direction"] == "in":
            background.add_task(_run_bot, event["message"]["id"])
    return {"ok": True}


@router.get("/recent")
def recent_webhooks(_: User = Depends(require_admin)) -> list[dict]:
    """Últimos 30 webhooks recibidos (más nuevo primero). Sirve para ver qué manda WAHA y si falló algo."""
    return webhook_log.recent()
