"""Modo aprendizaje: anota qué habría hecho el bot y lo compara con lo que hizo el equipo.

Solo lee conversaciones y mensajes, y solo escribe en sus propias tablas (bot_shadow_*, bot_observations,
bot_suggestions, bot_timing_stats, bot_learning_jobs). No manda ni encola mensajes, no toca la conversación,
no emite eventos y no conoce al proveedor de WhatsApp. Nada de lo que propone se aplica sin aprobación.
"""
import logging
import random
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime, timedelta

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.orm import Session, aliased

from app.config import get_settings
from app.db import SessionLocal
from app.models import (
    BotLearningJob,
    BotObservation,
    BotSettings,
    BotShadowLog,
    BotShadowQueue,
    BotSuggestion,
    BotTimingStat,
    Contact,
    Conversation,
    Message,
    WhatsAppNumber,
    utcnow,
)
from app.services import bot_ai, bot_brain, bot_rules, bot_timing
from app.services.bot_brain import CHAT_DOMAINS, MAX_BURST, as_utc, burst_wait
from app.services.bot_privacy import gives_alias, mask, shift_aliases
from app.services.bot_shifts import current_shift

log = logging.getLogger("uvicorn.error")

SHADOW, ACTIVE, HISTORY = "sombra", "activo", "historial"
AGREES, DISAGREES, UNANSWERED = "coincide", "desacuerdo", "sin_respuesta"
ADS, MAIN = "publicidad", "principal"
KINDS = (ADS, MAIN)
LEARN_FROM = {MAIN: (MAIN,), ADS: (ADS,), "ambos": KINDS}  # "Aprender de"

RESPONSE_WINDOW = timedelta(hours=6)
REPLY_SPAN = timedelta(minutes=2)  # "hola" y enseguida el alias son una sola respuesta del equipo
MAX_MESSAGE_AGE = timedelta(minutes=15)  # lo que llega atrasado lo toma "Analizar historial"
OBSERVE_BATCH = 500
HISTORY_BATCH = 25  # conversaciones
MAX_TEXT, MAX_RESPONSE = 500, 300
_LABELS = {
    bot_brain.RECEIPT: "[imagen o PDF]", bot_brain.STICKER: "[sticker]", bot_brain.AUDIO: "[audio]",
    bot_brain.LOCATION: "[ubicación]", bot_brain.CONTACT: "[contacto]", bot_brain.FILE: "[archivo]",
}


def settings_row(db: Session) -> BotSettings:
    return db.get(BotSettings, 1) or BotSettings(
        id=1, enabled=False, learning_enabled=True, learn_from=MAIN, learning_retention_days=90, ready_percent=95, ready_conversations=200,
        use_real_timing=False, instructions="",
    )


def learning_kinds(db: Session) -> tuple[str, ...]:
    """Tipos de número de los que se aprende. Los demás no se observan ni se mandan a la IA."""
    return LEARN_FROM.get(settings_row(db).learn_from, LEARN_FROM[MAIN])


def is_learning(db: Session, conversation: Conversation) -> bool:
    return (
        settings_row(db).learning_enabled
        and conversation.number.learning_enabled
        and conversation.number.kind in learning_kinds(db)  # el tipo que tiene ahora
        and conversation.number.status != "DELETED"
        and conversation.contact.chat_id.endswith(CHAT_DOMAINS)
    )


# ---------- ráfagas ----------


def note_incoming(conversation_id: int, message_id: int, *, now: datetime | None = None) -> None:
    """Llegó un mensaje: vuelve a empezar la espera de la ráfaga. Va en su propia transacción y nunca falla hacia afuera."""
    now = now or utcnow()
    try:
        with SessionLocal() as db:
            conversation, message = db.get(Conversation, conversation_id), db.get(Message, message_id)
            if not is_learning(db, conversation) or now - as_utc(message.created_at) > MAX_MESSAGE_AGE:
                return
            if bot_brain.message_kind(message) == bot_brain.EMPTY:
                return
            due = now + timedelta(seconds=burst_wait(settings_row(db)))
            row = db.get(BotShadowQueue, conversation_id)
            if row:
                row.due_at = due
            else:
                db.add(BotShadowQueue(conversation_id=conversation_id, first_message_id=message_id, due_at=due))
            db.commit()
    except Exception:
        log.exception("Aprendizaje: no se pudo anotar un mensaje de la conversación %s", conversation_id)


def due_shadows(db: Session, now: datetime, limit: int = 20) -> list[int]:
    """Ráfagas terminadas. Si el bot todavía tiene que analizar la misma, primero le toca a él."""
    return list(db.scalars(
        select(BotShadowQueue.conversation_id)
        .join(Conversation, Conversation.id == BotShadowQueue.conversation_id)
        .where(BotShadowQueue.due_at <= now, Conversation.bot_due_at.is_(None))
        .order_by(BotShadowQueue.due_at)
        .limit(limit)
    ))


def shadow_burst(
    conversation_id: int, *, now: datetime | None = None, rng: random.Random = random, classify: Callable | None = None
) -> int:
    """Anota qué habría hecho el bot con la ráfaga. Devuelve cuántos registros agregó."""
    now = now or utcnow()
    if not get_settings().bot_learning_use_ai:
        classify = _rules_only
    with SessionLocal() as db:
        row = db.get(BotShadowQueue, conversation_id)
        if row is None or as_utc(row.due_at) > now:
            return 0
        due, added = row.due_at, 0
        conversation = db.get(Conversation, conversation_id)
        if is_learning(db, conversation):
            messages = db.scalars(
                select(Message)
                .where(Message.conversation_id == conversation_id, Message.id >= row.first_message_id)
                .order_by(Message.id)
            ).all()
            for batch, _ in split_bursts(messages, burst_wait(settings_row(db))):
                added += _rehearse_and_log(db, conversation, batch, SHADOW, rng=rng, classify=classify)
        # Si mientras tanto escribió algo más, la fila queda: lo ya anotado no se repite
        db.execute(delete(BotShadowQueue).where(BotShadowQueue.conversation_id == conversation_id, BotShadowQueue.due_at == due))
        db.commit()
        return added


def drop_shadow(conversation_id: int) -> None:
    """Falló el análisis: se descarta para no reintentar para siempre."""
    with SessionLocal() as db:
        db.execute(delete(BotShadowQueue).where(BotShadowQueue.conversation_id == conversation_id))
        db.commit()


def split_bursts(messages: Sequence[Message], wait: int) -> list[tuple[list[Message], Message | None]]:
    """Mensajes seguidos del cliente, cortados por una respuesta del negocio o por una pausa. (ráfaga, lo que la cortó)"""
    bursts: list[tuple[list[Message], Message | None]] = []
    current: list[Message] = []
    for message in messages:
        if bot_brain.message_kind(message) == bot_brain.EMPTY:
            continue
        outgoing = message.direction == "out"
        paused = bool(current) and as_utc(message.created_at) - as_utc(current[-1].created_at) > timedelta(seconds=wait)
        if current and (outgoing or paused):
            bursts.append((current[-MAX_BURST:], message if outgoing else None))
            current = []
        if not outgoing:
            current.append(message)
    if current:
        bursts.append((current[-MAX_BURST:], None))
    return bursts


def _already_logged(db: Session, conversation_id: int, batch: Sequence[Message]) -> bool:
    return db.scalar(
        select(BotShadowLog.id).where(
            BotShadowLog.conversation_id == conversation_id,
            BotShadowLog.first_message_id <= batch[-1].id,
            BotShadowLog.last_message_id >= batch[0].id,
        ).limit(1)
    ) is not None


def _alias_delivered(db: Session, conversation: Conversation, before_id: int, aliases: Sequence[str]) -> bool:
    """Con el bot apagado, el alias lo entrega una persona: cuenta igual para entender lo que sigue."""
    if conversation.alias_sent_at is not None:
        return True
    bodies = db.scalars(
        select(Message.body)
        .where(Message.conversation_id == conversation.id, Message.direction == "out", Message.id < before_id)
        .order_by(Message.id.desc())
        .limit(50)
    )
    return any(gives_alias(body, aliases) for body in bodies)


def _rehearse_and_log(
    db: Session,
    conversation: Conversation,
    batch: Sequence[Message],
    mode: str,
    *,
    rng: random.Random = random,
    classify: Callable | None = None,
    knowledge: bot_brain.Knowledge | None = None,
) -> int:
    if _already_logged(db, conversation.id, batch):
        return 0
    aliases = shift_aliases(db)
    context = replace(
        bot_brain.read_context(db, conversation, batch),
        alias_delivered=_alias_delivered(db, conversation, batch[0].id, aliases),
    )
    result = bot_brain.rehearse(
        db, [bot_brain.Incoming(m.body, bot_brain.message_kind(m)) for m in batch], context,
        now=as_utc(batch[-1].created_at), rng=rng, classify=classify, number_kind=conversation.number.kind, knowledge=knowledge,
    )
    if result is None:
        return 0
    _add_log(db, conversation, batch, result.decision, result.replies, mode, aliases)
    return 1


def _add_log(
    db: Session, conversation: Conversation, batch: Sequence[Message], decision: bot_brain.Decision,
    replies: Sequence[str], mode: str, aliases: Sequence[str],
) -> None:
    at = as_utc(batch[-1].created_at)
    shift = current_shift(db, at)
    text = "\n".join(mask(m.body, aliases) if m.body.strip() else _LABELS.get(bot_brain.message_kind(m), "") for m in batch)
    db.add(
        BotShadowLog(
            conversation_id=conversation.id, number_id=conversation.number_id, number_kind=conversation.number.kind,
            first_message_id=batch[0].id, last_message_id=batch[-1].id, text=text[:MAX_TEXT], intent=decision.intent,
            source=HISTORY if mode == HISTORY else decision.source, faq_id=decision.faq_id, confidence=decision.confidence,
            would_reply=mask("\n".join(replies), aliases), mode=mode, shift=shift.name if shift else None, created_at=at,
        )
    )
    db.flush()


def log_active(
    db: Session, conversation: Conversation, batch: Sequence[Message], decision: bot_brain.Decision, plan: bot_brain.Plan,
    now: datetime,
) -> None:
    """El bot está atendiendo: se guarda lo que decidió, sin volver a analizarlo. Un error acá no frena al bot."""
    if not is_learning(db, conversation):
        return
    try:
        with db.begin_nested():
            if not _already_logged(db, conversation.id, batch):
                shift = current_shift(db, now)
                replies = bot_brain.render_replies(db, plan, shift.alias.strip() if shift else "", random.Random(0))
                _add_log(db, conversation, batch, decision, replies, ACTIVE, shift_aliases(db))
    except Exception:
        log.exception("Aprendizaje: no se pudo guardar la decisión de la conversación %s", conversation.id)


# ---------- qué hizo el equipo ----------


def _has_content(message=Message):
    return or_(message.body != "", message.has_media.is_(True), message.kind.is_not(None))


def _is_human(message=Message):
    return and_(message.direction == "out", message.is_bot.is_(False), _has_content(message))


def observe(now: datetime | None = None, limit: int = OBSERVE_BATCH) -> int:
    """Completa un lote de observaciones. Devuelve cuántas; menos que `limit` quiere decir que no queda nada listo."""
    now = now or utcnow()
    limit = min(limit, OBSERVE_BATCH)
    reply = aliased(Message)
    with SessionLocal() as db:
        answered = exists().where(
            reply.conversation_id == BotShadowLog.conversation_id, reply.id > BotShadowLog.last_message_id,
            _is_human(reply), reply.created_at <= now - REPLY_SPAN,  # le da tiempo a terminar de contestar
        )
        logs = db.scalars(
            select(BotShadowLog)
            .join(WhatsAppNumber, WhatsAppNumber.id == BotShadowLog.number_id)
            .where(
                WhatsAppNumber.kind.in_(learning_kinds(db)),
                ~exists().where(BotObservation.log_id == BotShadowLog.id),
                or_(BotShadowLog.created_at <= now - RESPONSE_WINDOW, answered),
            )
            .order_by(BotShadowLog.id)
            .limit(limit)
        ).all()
        aliases = shift_aliases(db)
        for row in logs:
            db.add(_observation(db, row, aliases, now))
        db.commit()
        return len(logs)


def _observation(db: Session, row: BotShadowLog, aliases: Sequence[str], now: datetime) -> BotObservation:
    asked = as_utc(row.created_at)
    later = select(Message).where(Message.conversation_id == row.conversation_id, Message.id > row.last_message_id)
    first = db.scalar(later.where(_is_human()).order_by(Message.id).limit(1))
    if first is not None and as_utc(first.created_at) - asked > RESPONSE_WINDOW:
        first = None
    following = later.where(Message.direction == "in", _has_content(), Message.created_at <= asked + RESPONSE_WINDOW)
    if first is not None:
        following = following.where(Message.id < first.id)
    direct = db.scalar(following.order_by(Message.id).limit(1)) is None
    if first is None:
        return BotObservation(log_id=row.id, direct=direct, result=UNANSWERED, created_at=now)

    turn = [first]
    for message in db.scalars(
        select(Message).where(Message.conversation_id == row.conversation_id, Message.id > first.id).order_by(Message.id).limit(20)
    ):
        if message.direction == "in" or as_utc(message.created_at) - as_utc(first.created_at) > REPLY_SPAN:
            break
        if not message.is_bot and message.body.strip():
            turn.append(message)
    gave = any(gives_alias(m.body, aliases) for m in turn)
    response = "\n".join(mask(m.body, aliases) if m.body.strip() else "[archivo]" for m in turn)
    return BotObservation(
        log_id=row.id, response=response[:MAX_RESPONSE], operator_id=first.sent_by,
        seconds=max(0.0, (as_utc(first.created_at) - asked).total_seconds()), chars=len(first.body.strip()),
        gave_alias=gave, direct=direct, result=AGREES if gave == _detected(db, row, first.id) else DISAGREES, created_at=now,
    )


def _detected(db: Session, row: BotShadowLog, reply_id: int) -> bool:
    """El bot detectó el pedido en esta ráfaga o en otra que contestó la misma respuesta ("alias" ... "estás?")."""
    if row.intent == bot_rules.PIDE_ALIAS:
        return True
    previous = db.scalar(
        select(func.max(Message.id)).where(
            Message.conversation_id == row.conversation_id, Message.id < row.first_message_id, _is_human()
        )
    ) or 0
    return db.scalar(
        select(BotShadowLog.id).where(
            BotShadowLog.conversation_id == row.conversation_id, BotShadowLog.intent == bot_rules.PIDE_ALIAS,
            BotShadowLog.first_message_id > previous, BotShadowLog.last_message_id < reply_id,
            BotShadowLog.created_at >= row.created_at - RESPONSE_WINDOW,
        ).limit(1)
    ) is not None


# ---------- historial ----------


def job(db: Session, kind: str) -> BotLearningJob | None:
    return db.get(BotLearningJob, kind)


def _history_scope(cutoff: datetime, kinds: Sequence[str]):
    return (
        select(Conversation)
        .join(WhatsAppNumber, WhatsAppNumber.id == Conversation.number_id)
        .join(Contact, Contact.id == Conversation.contact_id)
        .where(
            Conversation.last_message_at >= cutoff, WhatsAppNumber.learning_enabled.is_(True),
            WhatsAppNumber.kind.in_(kinds),
            or_(*(Contact.chat_id.endswith(d, autoescape=True) for d in CHAT_DOMAINS)),
        )
    )


def start_history(db: Session, days: int, now: datetime | None = None) -> BotLearningJob:
    now = now or utcnow()
    days = min(days, settings_row(db).learning_retention_days)  # lo más viejo lo borraría la limpieza diaria
    row = job(db, HISTORY)
    if row is None:
        row = BotLearningJob(kind=HISTORY)
        db.add(row)
    cutoff = now - timedelta(days=days)
    row.status, row.days, row.cursor, row.done, row.added, row.error, row.started_at = "corriendo", days, 0, 0, 0, None, now
    row.total = db.scalar(select(func.count()).select_from(_history_scope(cutoff, learning_kinds(db)).subquery())) or 0
    db.commit()
    return row


def history_step(now: datetime | None = None, limit: int = HISTORY_BATCH) -> bool:
    """Procesa un lote de conversaciones y guarda hasta dónde llegó. True si todavía falta."""
    now = now or utcnow()
    with SessionLocal() as db:
        state = job(db, HISTORY)
        if state is None or state.status != "corriendo":
            return False
        cutoff = as_utc(state.started_at) - timedelta(days=state.days)
        conversations = db.scalars(
            _history_scope(cutoff, learning_kinds(db)).where(Conversation.id > state.cursor).order_by(Conversation.id).limit(limit)
        ).all()
        wait = burst_wait(settings_row(db))
        settled = now - timedelta(seconds=max(wait, 60))  # la ráfaga que está llegando la toma el modo sombra
        known: dict[str, bot_brain.Knowledge] = {}
        added = 0
        for conversation in conversations:
            kind = conversation.number.kind
            if kind not in known:
                known[kind] = bot_brain.load_knowledge(db, kind)
            messages = db.scalars(
                select(Message)
                .where(Message.conversation_id == conversation.id, Message.created_at >= cutoff)
                .order_by(Message.id)
            ).all()
            for batch, ended_by in split_bursts(messages, wait):
                if ended_by is not None and ended_by.is_bot:
                    continue  # la contestó el bot
                if as_utc(batch[-1].created_at) > settled:
                    continue
                added += _rehearse_and_log(db, conversation, batch, HISTORY, classify=_rules_only, knowledge=known[kind])
        if conversations:
            db.flush()
        # Solo si nadie lo pausó ni lo reinició mientras corría el lote
        last = len(conversations) < limit
        values = {
            "cursor": conversations[-1].id if conversations else state.cursor,
            "done": state.done + len(conversations), "added": state.added + added, "updated_at": now,
        }
        done = db.execute(
            update(BotLearningJob)
            .where(BotLearningJob.kind == HISTORY, BotLearningJob.started_at == state.started_at, BotLearningJob.cursor == state.cursor)
            .values(**values)
            .execution_options(synchronize_session=False)
        ).rowcount
        if done and last:
            db.execute(
                update(BotLearningJob).where(BotLearningJob.kind == HISTORY, BotLearningJob.status == "corriendo")
                .values(status="terminado").execution_options(synchronize_session=False)
            )
        if done:
            db.commit()
        else:
            db.rollback()
        return not last


def ai_enabled() -> bool:
    """El modo aprendizaje puede usar la IA (BOT_LEARNING_USE_AI) y hay una configurada."""
    return get_settings().bot_learning_use_ai and bot_ai.enabled()


def _rules_only(*_, **__) -> bot_ai.AiResult:
    return bot_ai.AiResult(reason="las reglas no alcanzaron")


def set_job(kind: str, status: str, error: str | None = None) -> None:
    with SessionLocal() as db:
        db.execute(update(BotLearningJob).where(BotLearningJob.kind == kind).values(status=status, error=error and error[:300]))
        db.commit()


# ---------- limpieza ----------


def apply_retention(now: datetime | None = None) -> int:
    now = now or utcnow()
    with SessionLocal() as db:
        old = BotShadowLog.created_at < now - timedelta(days=settings_row(db).learning_retention_days)
        db.execute(
            delete(BotObservation).where(BotObservation.log_id.in_(select(BotShadowLog.id).where(old)))
            .execution_options(synchronize_session=False)
        )
        removed = db.execute(delete(BotShadowLog).where(old).execution_options(synchronize_session=False)).rowcount
        db.commit()
        return removed


def wipe(db: Session) -> None:
    """Borra lo aprendido. Lo aprobado sigue en las listas del bot y lo rechazado no se vuelve a proponer."""
    for model in (BotObservation, BotShadowLog, BotShadowQueue, BotTimingStat, BotLearningJob):
        db.execute(delete(model))
    db.execute(delete(BotSuggestion).where(BotSuggestion.status == "pendiente"))
    db.commit()


def ads_data(db: Session) -> dict:
    def count(model, *where) -> int:
        return db.scalar(select(func.count()).select_from(model).where(*where)) or 0

    return {
        "observations": count(BotShadowLog, BotShadowLog.number_kind == ADS),
        "suggestions": count(BotSuggestion, BotSuggestion.scope == ADS, BotSuggestion.status == "pendiente"),
    }


def wipe_ads(db: Session) -> None:
    """Como `wipe`, pero solo lo que salió de números de publicidad."""
    logs = select(BotShadowLog.id).where(BotShadowLog.number_kind == ADS)
    for statement in (
        delete(BotObservation).where(BotObservation.log_id.in_(logs)),
        delete(BotShadowLog).where(BotShadowLog.number_kind == ADS),
        delete(BotTimingStat).where(BotTimingStat.number_kind == ADS),
        delete(BotSuggestion).where(BotSuggestion.scope == ADS, BotSuggestion.status == "pendiente"),
    ):
        db.execute(statement.execution_options(synchronize_session=False))
    db.commit()


# ---------- números para el panel ----------


def _ratio(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def _count(db: Session, kind: str, since: datetime | None) -> dict:
    where = [BotShadowLog.number_kind == kind, BotShadowLog.mode != ACTIVE]  # si contestó el bot, no hay con qué comparar
    if since is not None:
        where.append(BotShadowLog.created_at >= since)
    joined = select(BotShadowLog).join(BotObservation, BotObservation.log_id == BotShadowLog.id)
    counts = {
        (result, gave): n
        for result, gave, n in db.execute(
            joined.with_only_columns(BotObservation.result, BotObservation.gave_alias, func.count())
            .where(*where, BotObservation.direct.is_(True)).group_by(BotObservation.result, BotObservation.gave_alias)
        )
    }
    hits, missed = counts.get((AGREES, True), 0), counts.get((DISAGREES, True), 0)
    false_alarms, quiet = counts.get((DISAGREES, False), 0), counts.get((AGREES, False), 0)
    conversations = func.count(func.distinct(BotShadowLog.conversation_id))
    return {
        "observed": db.scalar(select(conversations).where(*where)) or 0,
        "compared": db.scalar(
            joined.with_only_columns(conversations).where(*where, BotObservation.result != UNANSWERED)
        ) or 0,
        "agreement": _ratio(hits + quiet, hits + quiet + missed + false_alarms),
        "coverage": _ratio(hits, hits + missed),
        "precision": _ratio(hits, hits + false_alarms),
        "unanswered": counts.get((UNANSWERED, False), 0),
    }


def card(db: Session, kind: str, since: datetime | None) -> dict:
    config = settings_row(db)
    shown, total = _count(db, kind, since), _count(db, kind, None)
    agreement, compared = total["agreement"], total["compared"]
    enough = compared >= config.ready_conversations
    return {
        "number_kind": kind,
        **{k: shown[k] for k in ("observed", "agreement", "coverage", "precision", "unanswered")},
        "ready": enough and agreement is not None and agreement * 100 >= config.ready_percent,
        "ready_agreement": agreement,
        "ready_compared": compared,
        "progress": min(1.0, compared / config.ready_conversations, (agreement or 0) * 100 / config.ready_percent),
    }


def disagreements(db: Session, kind: str | None, since: datetime | None, limit: int = 100, only: int | None = None):
    query = (
        select(BotShadowLog, BotObservation, Contact)
        .join(BotObservation, BotObservation.log_id == BotShadowLog.id)
        .join(Conversation, Conversation.id == BotShadowLog.conversation_id)
        .join(Contact, Contact.id == Conversation.contact_id)
        .order_by(BotShadowLog.created_at.desc(), BotShadowLog.id.desc())
        .limit(limit)
    )
    if only is not None:
        return db.execute(query.where(BotShadowLog.id == only)).all()
    query = query.where(BotObservation.result == DISAGREES, BotObservation.direct.is_(True), BotShadowLog.mode != ACTIVE)
    if kind:
        query = query.where(BotShadowLog.number_kind == kind)
    if since is not None:
        query = query.where(BotShadowLog.created_at >= since)
    return db.execute(query).all()


def refresh_timing(now: datetime | None = None) -> None:
    with SessionLocal() as db:
        bot_timing.rebuild(db, now or utcnow())
        db.commit()
