"""Qué entendió el bot y qué haría. Este módulo solo lee la base: lo usan el bot de verdad y el cuadro "Probar"."""
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from functools import partial

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import BotFaq, BotPhrase, BotSettings, Conversation, ConversationAttribution, Message
from app.services import bot_ai, bot_rules, bot_templates as tpl
from app.services.bot_privacy import shift_aliases
from app.services.bot_shifts import current_shift

MAX_MISSES = 2
MAX_BURST = 20  # mensajes de una ráfaga que se analizan juntos
CHAT_DOMAINS = ("@c.us", "@lid", "@s.whatsapp.net")  # solo chats individuales
CONTEXT_MESSAGES = 5
CONTEXT_GAP = timedelta(hours=6)  # lo más viejo ya no es parte de la misma charla
ALIAS_REPEAT_GAP = timedelta(minutes=10)

# Tipos de mensaje
TEXT, RECEIPT, STICKER, AUDIO, LOCATION, CONTACT, FILE, EMPTY = (
    "text", "receipt", "sticker", "audio", "location", "contact", "file", "empty",
)
FOR_A_PERSON = {AUDIO: "mandó un audio", LOCATION: "mandó una ubicación", CONTACT: "mandó un contacto", FILE: "mandó un archivo"}

SCOPE_ALL = "todos"  # alcance de frases y preguntas: todos | publicidad | principal

SOURCE_RULE, SOURCE_AI, SOURCE_NONE = "regla", "ia", "nada"


def burst_wait(config: BotSettings) -> int:
    return config.burst_wait if config.burst_wait is not None else max(0, get_settings().bot_burst_wait)


def as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)  # SQLite no guarda la zona


@dataclass(frozen=True)
class Incoming:
    text: str = ""
    kind: str = TEXT


@dataclass(frozen=True)
class Context:
    """Lo que venía pasando en la charla antes de los mensajes nuevos."""

    client: Sequence[str] = ()  # mensajes de texto del cliente (sin epígrafes de fotos ni PDF), del más viejo al más nuevo
    unanswered: Sequence[str] = ()  # los que escribió después del último mensaje del negocio
    last_out: str | None = None
    last_out_is_bot: bool = True
    alias_delivered: bool = False
    from_landing: bool = False  # el primer mensaje nuevo es el que arma la landing
    contact_name: str | None = None  # solo para taparlo antes de consultar a la IA


@dataclass(frozen=True)
class Decision:
    intent: str
    source: str
    confidence: float | None
    reason: str
    faq_id: int | None = None
    explicit: bool = True
    person: str | None = None  # motivo por el que pasa directo a una persona
    call: bot_ai.AiCall | None = None  # consulta a la IA, si hubo


@dataclass(frozen=True)
class State:
    """Estado del bot en la conversación."""

    has_alias: bool  # hay alias cargado para el turno
    alias_sent_at: datetime | None = None
    receipt_pending: bool = False
    misses: int = 0
    greeted: bool = False
    waiting: frozenset[tuple[str, int | None]] = frozenset()  # (tipo, faq_id) de lo que está por salir


@dataclass(frozen=True)
class Plan:
    replies: list[tuple[str, int | None]] = field(default_factory=list)  # (tipo, faq_id)
    hand_off: str | None = None
    receipt: bool = False
    misses: int = 0
    note: str = ""


# ---------- lectura ----------


def message_kind(message: Message) -> str:
    if message.kind:
        return message.kind
    if message.has_media:
        mime = message.media_mimetype
        if mime is None:
            return RECEIPT  # WAHA no informó el tipo: que lo mire una persona
        if mime == "image/webp":
            return STICKER
        if mime == "application/pdf" or mime.startswith("image/"):
            return RECEIPT
        return AUDIO if mime.startswith("audio/") else FILE
    return TEXT if message.body.strip() else EMPTY  # reacciones, llamadas y eventos sin texto


def read_context(db: Session, conversation: Conversation, batch: Sequence[Message]) -> Context:
    rows = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id, Message.id < batch[0].id)
        .order_by(Message.id.desc())
        .limit(CONTEXT_MESSAGES)
    ).all()
    start = as_utc(batch[0].created_at)
    rows = [m for m in reversed(rows) if m.body.strip() and start - as_utc(m.created_at) <= CONTEXT_GAP]
    last_out = next((i for i in range(len(rows) - 1, -1, -1) if rows[i].direction == "out"), None)
    first = db.scalar(select(func.min(Message.id)).where(Message.conversation_id == conversation.id))
    return Context(
        client=[m.body for m in rows if m.direction == "in" and message_kind(m) == TEXT],
        unanswered=[m.body for m in rows[0 if last_out is None else last_out + 1 :]],
        last_out=None if last_out is None else rows[last_out].body,
        last_out_is_bot=last_out is None or rows[last_out].is_bot,
        alias_delivered=conversation.alias_sent_at is not None,
        from_landing=batch[0].id == first
        and db.scalar(select(ConversationAttribution.id).where(ConversationAttribution.conversation_id == conversation.id))
        is not None,
        contact_name=conversation.contact.name,
    )


@dataclass(frozen=True)
class Knowledge:
    """Listas aprobadas que valen para un tipo de número."""

    phrases: Sequence[bot_rules.Phrase]
    faqs: Sequence[BotFaq]
    instructions: str = ""


def load_knowledge(db: Session, number_kind: str | None = None) -> Knowledge:
    """Las de alcance "todos" más las de ese tipo de número, que tienen prioridad."""

    def phrases(scope: str) -> list[bot_rules.Phrase]:
        rows = db.execute(
            select(BotPhrase.intent, BotPhrase.phrase)
            .where(BotPhrase.active.is_(True), BotPhrase.scope == scope).order_by(BotPhrase.id)
        )
        return bot_rules.build([tuple(r) for r in rows], [(f.id, f.examples) for f in faqs if f.scope == scope])

    scopes = [SCOPE_ALL] + ([number_kind] if number_kind else [])
    faqs = list(db.scalars(select(BotFaq).where(BotFaq.active.is_(True), BotFaq.scope.in_(scopes)).order_by(BotFaq.id)))
    own = [replace(p, scoped=True) for p in phrases(number_kind)] if number_kind else []
    config = db.get(BotSettings, 1)
    return Knowledge([*own, *phrases(SCOPE_ALL)], faqs, config.instructions if config else "")


# ---------- entender ----------


def understand(
    db: Session,
    batch: Sequence[Incoming],
    context: Context,
    classify: Callable[..., bot_ai.AiResult] | None = None,
    *,
    number_kind: str | None = None,
    knowledge: Knowledge | None = None,
) -> Decision | None:
    """Intención de los mensajes nuevos, analizados juntos. None si no hay nada que contestar."""
    kinds = {m.kind for m in batch}
    if RECEIPT in kinds and context.alias_delivered:
        return Decision(bot_rules.COMPROBANTE, SOURCE_RULE, 1.0, "imagen o PDF después de entregar el alias")
    person = next((reason for kind, reason in FOR_A_PERSON.items() if kind in kinds), None)
    if person is None and RECEIPT in kinds:
        person = "mandó una imagen o PDF sin que se le haya entregado el alias"
    texts = [m.text for m in batch if m.kind == TEXT and m.text.strip()]
    if person is None and not texts and STICKER in kinds:
        person = "mandó un sticker"
    if person:
        return Decision(bot_rules.OTRA_COSA, SOURCE_RULE, 1.0, person, person=person)
    if not texts:
        return None

    knowledge = knowledge or load_knowledge(db, number_kind)

    def rules(messages: list[str]) -> bot_rules.Rule | None:
        return bot_rules.analyze(
            messages, knowledge.phrases, last_out=context.last_out, last_out_is_bot=context.last_out_is_bot, previous=context.unanswered
        )

    rule = rules(texts)
    if rule is None and context.from_landing:  # el primer texto lo armó la landing
        texts = texts[1:]
        rule = rules(texts) if texts else bot_rules.Rule(bot_rules.SALUDO, 0.9, "mensaje armado por la landing")
    if rule:
        return Decision(rule.intent, SOURCE_RULE, rule.confidence, rule.reason, rule.faq_id, rule.explicit)

    result = (classify or bot_ai.classify)(
        texts,
        previous=context.client,
        alias_delivered=context.alias_delivered,
        instructions=knowledge.instructions,
        faqs=[bot_ai.AiFaq(f.id, f.title, f.examples) for f in knowledge.faqs],
        aliases=shift_aliases(db),
        contact_name=context.contact_name,
    )
    return Decision(
        result.intent, SOURCE_AI if result.answered else SOURCE_NONE, result.confidence, result.reason, result.faq_id,
        call=result.call,
    )


# ---------- qué hacer ----------


def make_plan(decision: Decision, state: State, texts: Sequence[str], now: datetime) -> Plan:
    intent = decision.intent
    if intent == bot_rules.CORTESIA:
        return Plan(misses=state.misses, note="no necesita respuesta")
    if intent == bot_rules.RECLAMO:
        return Plan(hand_off="el cliente reclamó", misses=state.misses)
    if decision.person or intent == bot_rules.OTRA_COSA:
        if state.receipt_pending:
            return Plan(misses=state.misses, note="ya hay una persona avisada por el comprobante")
        if decision.person:
            return Plan(hand_off=decision.person, misses=state.misses)
        misses = state.misses + 1
        if misses >= MAX_MISSES or any(bot_rules.is_question(t) for t in texts):
            return Plan(hand_off="el bot no entendió", misses=misses)
        return Plan([] if (tpl.NO_ENTENDI, None) in state.waiting else [(tpl.NO_ENTENDI, None)], misses=misses)

    if intent == bot_rules.COMPROBANTE:
        if state.receipt_pending:
            return Plan(note="ya había un comprobante en revisión")  # segunda foto del mismo pago
        return Plan([(tpl.REVISAR, None)], receipt=True)

    greeting = [] if state.greeted else [(tpl.SALUDO, None)]
    if intent == bot_rules.PIDE_ALIAS:
        if not state.has_alias:
            return Plan(hand_off="no hay alias cargado para este turno")
        if (tpl.ALIAS, None) in state.waiting:
            return Plan(note="el alias ya está por salir")
        recent = state.alias_sent_at is not None and now - as_utc(state.alias_sent_at) < ALIAS_REPEAT_GAP
        if recent and not decision.explicit:
            return Plan(note="el alias se entregó hace menos de 10 minutos")
        return Plan([*greeting, (tpl.ALIAS, None)])
    if intent == bot_rules.FAQ:
        item = (tpl.FAQ, decision.faq_id)
        return Plan(note="esa respuesta ya está por salir") if item in state.waiting else Plan([*greeting, item])

    # Saludo solo: si ya hay algo por salir, no hace falta otro
    return Plan([] if state.receipt_pending or state.waiting else [(tpl.SALUDO, None)])


# ---------- probar ----------


@dataclass(frozen=True)
class Rehearsal:
    """Lo que el bot haría, sin hacerlo."""

    decision: Decision
    plan: Plan
    replies: list[str]


def render_replies(db: Session, plan: Plan, alias: str, rng: random.Random) -> list[str]:
    replies = []
    for kind, faq_id in plan.replies:
        if kind == tpl.FAQ:
            faq = db.get(BotFaq, faq_id)
            replies.append(faq.answer if faq else "")
        else:
            replies.append(rng.choice(tpl.TEMPLATES[kind]).replace("{alias}", alias))
    return replies


def rehearse(
    db: Session,
    batch: Sequence[Incoming],
    context: Context,
    *,
    now: datetime,
    rng: random.Random = random,
    classify: Callable[..., bot_ai.AiResult] | None = None,
    number_kind: str | None = None,
    knowledge: Knowledge | None = None,
) -> Rehearsal | None:
    """Decisión sin efectos: la usan el cuadro "Probar" y el modo aprendizaje. Solo lee la base."""
    decision = understand(db, batch, context, classify, number_kind=number_kind, knowledge=knowledge)
    if decision is None:
        return None
    shift = current_shift(db, now)
    alias = shift.alias.strip() if shift else ""
    plan = make_plan(decision, State(has_alias=bool(alias)), [m.text for m in batch if m.text.strip()], now)
    return Rehearsal(decision, plan, render_replies(db, plan, alias, rng))


def simulate(
    db: Session,
    messages: Sequence[str],
    *,
    now: datetime,
    rng: random.Random = random,
    classify: Callable[..., bot_ai.AiResult] | None = None,
    number_kind: str | None = None,
) -> dict:
    """Lo que pasaría con un cliente nuevo que manda estos mensajes seguidos. No escribe ni manda nada."""
    messages = [m for m in messages if m.strip()]
    result = rehearse(
        db, [Incoming(m) for m in messages], Context(), now=now, rng=rng,
        classify=classify or partial(bot_ai.classify, trace=True), number_kind=number_kind,
    )
    decision, plan = result.decision, result.plan
    faq = db.get(BotFaq, decision.faq_id) if decision.faq_id is not None else None
    return {
        "normalized": bot_rules.normalize("\n".join(messages)),
        "intent": decision.intent,
        "source": decision.source,
        "confidence": decision.confidence,
        "reason": decision.reason,
        "faq_id": decision.faq_id,
        "faq_title": faq.title if faq else None,
        "replies": result.replies,
        "hand_off": plan.hand_off,
        "receipt": plan.receipt,
        "note": plan.note,
    }
