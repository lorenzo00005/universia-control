"""Bot de atención: decide qué responder y cuándo le pasa la conversación a una persona.

Cada mensaje entrante solo anota cuándo hay que analizar la ráfaga (note_incoming); el worker llama a
handle_burst cuando el cliente dejó de escribir. Acá se encolan respuestas (tabla bot_outbox); las manda
services/bot_worker.py con demoras humanas. Qué se entendió y qué se contesta lo decide services/bot_brain.py.
"""
import random
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import (
    BotDecision,
    BotOutbox,
    BotSettings,
    Conversation,
    Message,
    PipelineStage,
    utcnow,
)
from app.schemas import ConversationOut
from app.services import bot_brain, bot_learning, bot_rules, bot_templates as tpl, bot_timing
from app.services.bot_brain import CHAT_DOMAINS, MAX_BURST, as_utc, burst_wait
from app.services.bot_shifts import current_shift

REPLY_DELAY = (8, 45)  # segundos antes de empezar a escribir
RECEIPT_DELAY = (20, 90)
QUEUE_DELAY = (4, 6)  # se suma por cada mensaje que ya espera en la cola
MAX_MESSAGE_AGE = timedelta(minutes=15)  # historial sincronizado o entregas atrasadas: no se contestan
GREETING_GAP = timedelta(hours=6)
DONE_GAP = timedelta(minutes=10)
DECISIONS_KEPT = 100
WAITING = ("pending", "typing")  # todavía se pueden cancelar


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


def is_on(db: Session, conversation: Conversation) -> bool:
    """Encendido en general y en el número. Apagado, el bot tampoco marca chats."""
    return bot_settings(db).enabled and conversation.number.bot_enabled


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
    if kind not in tpl.TEMPLATES:
        return 0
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
    delay: tuple[float, float] = REPLY_DELAY,
    faq_id: int | None = None,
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
                faq_id=faq_id if kind == tpl.FAQ else None,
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
    clear_burst(conversation)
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
    clear_burst(conversation)
    cancel_pending(db, conversation, "escribió un operador")


def reactivate(db: Session, conversation: Conversation) -> None:
    conversation.bot_active = True
    conversation.bot_misses = 0
    conversation.needs_human = False
    clear_burst(conversation)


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


def clear_burst(conversation: Conversation) -> None:
    conversation.bot_burst_from = conversation.bot_due_at = None


def note_incoming(db: Session, conversation: Conversation, message: Message, *, now: datetime | None = None) -> None:
    """Mensaje recién guardado (con la conversación bloqueada): cada uno vuelve a empezar la espera de la ráfaga."""
    now = now or utcnow()
    if now - as_utc(message.created_at) > MAX_MESSAGE_AGE or not is_enabled(db, conversation):
        return
    if bot_brain.message_kind(message) == bot_brain.EMPTY:
        return
    if conversation.bot_due_at is None or conversation.bot_burst_from is None:
        conversation.bot_burst_from = message.id
    conversation.bot_due_at = now + timedelta(seconds=burst_wait(bot_settings(db)))


def due_bursts(db: Session, now: datetime, busy: list[int], limit: int) -> list[int]:
    """Conversaciones en las que el cliente ya dejó de escribir."""
    query = select(Conversation.id).where(Conversation.bot_due_at <= now).order_by(Conversation.bot_due_at)
    if busy:
        query = query.where(Conversation.id.not_in(busy))
    return list(db.scalars(query.limit(limit)))


def handle_burst(
    conversation_id: int, *, now: datetime | None = None, rng: random.Random = random, classify: Callable | None = None
) -> list[dict]:
    """Analiza juntos los mensajes de la ráfaga y encola la respuesta. Devuelve los eventos para el panel."""
    now = now or utcnow()
    with SessionLocal() as db:
        conversation = db.get(Conversation, conversation_id)
        if conversation is None or conversation.bot_due_at is None or as_utc(conversation.bot_due_at) > now:
            return []
        due = as_utc(conversation.bot_due_at)
        batch = db.scalars(
            select(Message)
            .where(
                Message.conversation_id == conversation_id, Message.direction == "in",
                Message.id >= (conversation.bot_burst_from or 0),
            )
            .order_by(Message.id.desc())
            .limit(MAX_BURST)
        ).all()[::-1]
        batch = [m for m in batch if bot_brain.message_kind(m) != bot_brain.EMPTY]
        decision, expired = None, False
        if batch and is_enabled(db, conversation):
            expired = now - as_utc(batch[-1].created_at) > MAX_MESSAGE_AGE  # el sistema estuvo apagado
            if not expired:
                incoming = [bot_brain.Incoming(m.body, bot_brain.message_kind(m)) for m in batch]
                decision = bot_brain.understand(db, incoming, bot_brain.read_context(db, conversation, batch), classify, number_kind=conversation.number.kind)
        db.commit()  # la IA pudo tardar: se decide con el estado actual

        conversation = lock_conversation(db, conversation_id)
        if conversation.bot_due_at is None or as_utc(conversation.bot_due_at) != due:
            return []  # escribió algo más mientras tanto: se analiza todo junto cuando termine
        clear_burst(conversation)
        events: list[dict] = []
        if is_enabled(db, conversation):
            if expired:
                events = hand_off(db, conversation, "el mensaje venció sin analizarse")
            elif decision:
                texts = [m.body for m in batch if m.body.strip()]
                plan = _plan(db, conversation, decision, texts, now)
                _log(db, conversation, decision, texts, now)
                bot_learning.log_active(db, conversation, batch, decision, plan, now)
                events = _apply(db, conversation, decision, plan, now, rng)
        db.commit()
        return events


def give_up_burst(conversation_id: int) -> list[dict]:
    """Falló el análisis: no se reintenta para siempre, sigue una persona."""
    with SessionLocal() as db:
        conversation = lock_conversation(db, conversation_id)
        if is_on(db, conversation):
            events = hand_off(db, conversation, "error analizando el mensaje")
        else:  # lo apagaron mientras analizaba
            clear_burst(conversation)
            events = []
        db.commit()
        return events


def _log(db: Session, conversation: Conversation, decision: bot_brain.Decision, texts: list[str], now: datetime) -> None:
    call = decision.call
    db.add(
        BotDecision(
            conversation_id=conversation.id, text="\n".join(texts)[:2000], intent=decision.intent, source=decision.source,
            confidence=decision.confidence, reason=decision.reason[:400], faq_id=decision.faq_id, created_at=now,
            ai_provider=call.provider if call else None, ai_model=call.model if call else None,
            ai_tokens_in=call.tokens_in if call else None, ai_tokens_out=call.tokens_out if call else None,
        )
    )
    db.flush()
    oldest = db.scalar(select(BotDecision.id).order_by(BotDecision.id.desc()).offset(DECISIONS_KEPT - 1).limit(1))
    if oldest is not None:
        db.execute(delete(BotDecision).where(BotDecision.id < oldest))


def _plan(
    db: Session, conversation: Conversation, decision: bot_brain.Decision, texts: list[str], now: datetime
) -> bot_brain.Plan:
    shift = current_shift(db, now)
    waiting = db.execute(
        select(BotOutbox.kind, BotOutbox.faq_id).where(
            BotOutbox.conversation_id == conversation.id, BotOutbox.status.in_(WAITING)
        )
    )
    state = bot_brain.State(
        has_alias=bool(shift and shift.alias.strip()),
        alias_sent_at=conversation.alias_sent_at,
        receipt_pending=conversation.receipt_pending,
        misses=conversation.bot_misses,
        greeted=_has_item(db, conversation, tpl.SALUDO, since=now - GREETING_GAP),
        waiting=frozenset((kind, faq_id) for kind, faq_id in waiting),
    )
    return bot_brain.make_plan(decision, state, texts, now)


def _apply(
    db: Session, conversation: Conversation, decision: bot_brain.Decision, plan: bot_brain.Plan, now: datetime, rng: random.Random
) -> list[dict]:
    conversation.bot_misses = plan.misses
    if plan.hand_off:
        return hand_off(db, conversation, plan.hand_off)
    if plan.receipt:
        conversation.receipt_pending = True
        conversation.needs_human = True
        cancel_pending(db, conversation, "llegó un comprobante")
    if plan.replies:
        real = bot_timing.real_pace(db, conversation.number.kind, now)
        delay = real.delay if real else RECEIPT_DELAY if plan.receipt else REPLY_DELAY
        enqueue(db, conversation, [kind for kind, _ in plan.replies], now=now, rng=rng, delay=delay, faq_id=decision.faq_id)
    return [attention_event(conversation, "receipt")] if plan.receipt else []
