"""Bot de atención: decide qué responder y cuándo le pasa la conversación a una persona.

Acá solo se encolan respuestas (tabla bot_outbox); las manda services/bot_worker.py con demoras humanas.
"""
import random
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import (
    BotOutbox,
    BotSettings,
    Conversation,
    ConversationAttribution,
    Message,
    PipelineStage,
    utcnow,
)
from app.schemas import ConversationOut
from app.services import bot_ai, bot_rules, bot_templates as tpl
from app.services.bot_shifts import current_shift

MAX_MISSES = 2
REPLY_DELAY = (8, 45)  # segundos antes de empezar a escribir
RECEIPT_DELAY = (20, 90)
QUEUE_DELAY = (4, 6)  # se suma por cada mensaje que ya espera en la cola
MAX_MESSAGE_AGE = timedelta(minutes=15)  # historial sincronizado o entregas atrasadas: no se contestan
GREETING_GAP = timedelta(hours=6)
DONE_GAP = timedelta(minutes=10)
WAITING = ("pending", "typing")  # todavía se pueden cancelar
CHAT_DOMAINS = ("@c.us", "@lid", "@s.whatsapp.net")  # solo chats individuales


def as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)  # SQLite no guarda la zona


def bot_settings(db: Session) -> BotSettings:
    row = db.get(BotSettings, 1)
    if row is None:
        row = BotSettings(id=1, enabled=False, send_done=True)
        db.add(row)
        db.flush()
    return row


def lock_conversation(db: Session, conversation_id: int) -> Conversation | None:
    """Relee la conversación con la fila bloqueada: webhook, operador y worker no se pisan."""
    db.execute(select(Conversation.id).where(Conversation.id == conversation_id).with_for_update())
    return db.get(Conversation, conversation_id, populate_existing=True)


def is_enabled(db: Session, conversation: Conversation) -> bool:
    return (
        conversation.bot_active
        and conversation.contact.chat_id.endswith(CHAT_DOMAINS)
        and conversation.number.bot_enabled
        and conversation.number.status != "DELETED"
        and bot_settings(db).enabled
    )


def conversation_event(conversation: Conversation) -> dict:
    return {"type": "conversation", "conversation": ConversationOut.model_validate(conversation).model_dump(mode="json")}


def attention_event(conversation: Conversation, reason: str) -> dict:
    """reason: receipt (llegó un comprobante) | human (el bot no puede seguir)."""
    return {**conversation_event(conversation), "type": "attention", "reason": reason}


# ---------- cola ----------


def cancel_pending(db: Session, conversation: Conversation, reason: str) -> int:
    result = db.execute(
        update(BotOutbox)
        .where(BotOutbox.conversation_id == conversation.id, BotOutbox.status.in_(WAITING))
        .values(status="cancelled", error=reason)
        .execution_options(synchronize_session="fetch")
    )
    return result.rowcount


def _has_item(db: Session, conversation: Conversation, kind: str | None = None, since: datetime | None = None) -> bool:
    """Hay un mensaje en espera (o, con `since`, también uno mandado desde esa hora)."""
    query = select(BotOutbox).where(BotOutbox.conversation_id == conversation.id)
    if kind:
        query = query.where(BotOutbox.kind == kind)
    query = query.where(BotOutbox.status.in_(WAITING if since is None else (*WAITING, "sending", "sent")))
    rows = db.scalars(query).all()
    return any(since is None or as_utc(r.created_at) >= since for r in rows)


def _pick_variant(db: Session, conversation: Conversation, kind: str, rng: random.Random) -> int:
    last = db.scalar(
        select(BotOutbox.variant)
        .where(BotOutbox.conversation_id == conversation.id, BotOutbox.kind == kind)
        .order_by(BotOutbox.id.desc())
        .limit(1)
    )
    return rng.choice([i for i in range(len(tpl.TEMPLATES[kind])) if i != last])


def enqueue(
    db: Session,
    conversation: Conversation,
    kinds: list[str],
    *,
    now: datetime,
    rng: random.Random,
    delay: tuple[int, int] = REPLY_DELAY,
) -> None:
    """Agrega una respuesta (uno o más mensajes seguidos) a la cola."""
    waiting = db.scalar(select(func.count()).select_from(BotOutbox).where(BotOutbox.status.in_(WAITING))) or 0
    seconds = rng.uniform(*delay) + sum(rng.uniform(*QUEUE_DELAY) for _ in range(waiting))
    last_message = db.scalar(select(func.max(Message.id)).where(Message.conversation_id == conversation.id)) or 0
    for kind in kinds:
        db.add(
            BotOutbox(
                conversation_id=conversation.id,
                kind=kind,
                variant=_pick_variant(db, conversation, kind, rng),
                not_before=now + timedelta(seconds=seconds),
                after_message_id=last_message,
                created_at=now,
            )
        )
        db.flush()


def operator_wrote_since(db: Session, item: BotOutbox) -> bool:
    return (
        db.scalar(
            select(Message.id)
            .where(
                Message.conversation_id == item.conversation_id,
                Message.direction == "out",
                Message.is_bot.is_(False),
                Message.id > item.after_message_id,
            )
            .limit(1)
        )
        is not None
    )


# ---------- cambios de estado ----------


def hand_off(db: Session, conversation: Conversation, reason: str) -> list[dict]:
    """Apaga el bot en la conversación y pide una persona."""
    conversation.bot_active = False
    cancel_pending(db, conversation, reason)
    return flag_human(conversation)


def flag_human(conversation: Conversation) -> list[dict]:
    already = conversation.needs_human
    conversation.needs_human = True
    return [conversation_event(conversation) if already else attention_event(conversation, "human")]


def operator_wrote(db: Session, conversation: Conversation) -> None:
    """Un operador tomó la conversación (desde el panel o desde el teléfono)."""
    conversation.bot_active = False
    conversation.needs_human = False
    cancel_pending(db, conversation, "escribió un operador")


def reactivate(db: Session, conversation: Conversation) -> None:
    conversation.bot_active = True
    conversation.bot_misses = 0
    conversation.needs_human = False


def clear_attention(db: Session, conversation: Conversation) -> None:
    conversation.needs_human = False
    conversation.receipt_pending = False


def is_won_stage(db: Session, stage_id: int | None) -> bool:
    stage = db.get(PipelineStage, stage_id) if stage_id is not None else None
    return bool(stage and stage.is_won)


def on_sale(db: Session, conversation: Conversation, *, now: datetime | None = None, rng: random.Random = random) -> None:
    """Una persona marcó la venta: se resetea el estado y, si el bot seguía a cargo, avisa "listo"."""
    now = now or utcnow()
    active = is_enabled(db, conversation)
    conversation.bot_misses = 0
    clear_attention(db, conversation)
    if not active:
        return
    # Arrastrar a "Ganado" y después cargar el monto es una sola venta: un solo aviso
    if bot_settings(db).send_done and not _has_item(db, conversation, tpl.LISTO, since=now - DONE_GAP):
        cancel_pending(db, conversation, "se cerró la venta")
        enqueue(db, conversation, [tpl.LISTO], now=now, rng=rng)


def is_own_echo(db: Session, conversation: Conversation, body: str) -> bool:
    """WAHA también avisa de lo que manda el bot, a veces antes de que se guarde: no es un operador."""
    since = utcnow() - timedelta(minutes=10)
    rows = db.scalars(
        select(BotOutbox).where(
            BotOutbox.conversation_id == conversation.id,
            BotOutbox.status.in_(("sending", "sent", "failed")),
            BotOutbox.body == body.strip(),
        )
    ).all()
    return any(r.started_at and as_utc(r.started_at) >= since for r in rows)


# ---------- mensajes entrantes ----------


def _is_receipt_file(message: Message) -> bool:
    mime = message.media_mimetype
    if mime is None:
        return True  # WAHA no informó el tipo: que lo mire una persona
    return mime == "application/pdf" or (mime.startswith("image/") and mime != "image/webp")


def _detect(db: Session, message: Message, classify: Callable[[str], str]) -> str | None:
    """Intención del mensaje, o None si no hay nada que contestar."""
    if message.has_media:
        if message.media_mimetype == "image/webp":
            return None  # sticker
        return bot_rules.COMPROBANTE if _is_receipt_file(message) else bot_rules.OTRA_COSA
    if not message.body.strip():
        return None  # reacciones, llamadas y eventos sin texto
    intent = bot_rules.classify_rules(message.body)
    if intent is not None:
        return intent
    first = db.scalar(select(func.min(Message.id)).where(Message.conversation_id == message.conversation_id))
    if message.id == first and db.scalar(
        select(ConversationAttribution.id).where(ConversationAttribution.conversation_id == message.conversation_id)
    ):
        return bot_rules.SALUDO  # texto armado por la landing
    return classify(message.body)


def handle_incoming(
    message_id: int,
    *,
    now: datetime | None = None,
    rng: random.Random = random,
    classify: Callable[[str], str] | None = None,
) -> list[dict]:
    """Procesa un mensaje recién guardado. Devuelve los eventos para el panel."""
    now = now or utcnow()
    with SessionLocal() as db:
        message = db.get(Message, message_id)
        if message is None or message.direction != "in" or now - as_utc(message.created_at) > MAX_MESSAGE_AGE:
            return []
        if not is_enabled(db, message.conversation):
            return []
        intent = _detect(db, message, classify or bot_ai.classify)
        if intent is None:
            return []
        db.commit()  # la IA pudo tardar: se decide con el estado actual
        conversation = lock_conversation(db, message.conversation_id)
        if conversation is None or not is_enabled(db, conversation):
            return []
        events = _act(db, conversation, message, intent, now, rng)
        db.commit()
        return events


def _act(
    db: Session, conversation: Conversation, message: Message, intent: str, now: datetime, rng: random.Random
) -> list[dict]:
    if intent == bot_rules.CORTESIA:
        return []
    if intent == bot_rules.RECLAMO:
        return hand_off(db, conversation, "el cliente reclamó")

    if intent == bot_rules.OTRA_COSA:
        if conversation.receipt_pending:
            return []  # ya está avisada una persona y el cliente espera la revisión
        conversation.bot_misses += 1
        if conversation.bot_misses >= MAX_MISSES or bot_rules.is_question(message.body):
            return hand_off(db, conversation, "el bot no entendió")
        if not _has_item(db, conversation, tpl.NO_ENTENDI):
            enqueue(db, conversation, [tpl.NO_ENTENDI], now=now, rng=rng)
        return []

    conversation.bot_misses = 0
    if intent == bot_rules.COMPROBANTE:
        if conversation.receipt_pending:
            return []  # segunda foto del mismo pago
        conversation.receipt_pending = True
        conversation.needs_human = True
        cancel_pending(db, conversation, "llegó un comprobante")
        enqueue(db, conversation, [tpl.REVISAR], now=now, rng=rng, delay=RECEIPT_DELAY)
        return [attention_event(conversation, "receipt")]

    if intent == bot_rules.PIDE_ALIAS:
        shift = current_shift(db, now)
        if shift is None or not shift.alias.strip():
            return hand_off(db, conversation, "no hay alias cargado para este turno")
        if not _has_item(db, conversation, tpl.ALIAS):
            greeted = _has_item(db, conversation, tpl.SALUDO, since=now - GREETING_GAP)
            enqueue(db, conversation, [tpl.ALIAS] if greeted else [tpl.SALUDO, tpl.ALIAS], now=now, rng=rng)
        return []

    # Saludo solo: si ya hay algo por salir, no hace falta otro
    if not conversation.receipt_pending and not _has_item(db, conversation):
        enqueue(db, conversation, [tpl.SALUDO], now=now, rng=rng)
    return []
