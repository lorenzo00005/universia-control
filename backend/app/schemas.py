from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(ORM):
    id: int
    email: str
    name: str
    role: str


NumberKind = Literal["publicidad", "principal"]
Scope = Literal["todos", "publicidad", "principal"]


class NumberCreate(BaseModel):
    session_name: str = Field(pattern=r"^[a-z0-9_-]{2,40}$")
    label: str = Field(min_length=1, max_length=120)


class NumberOut(ORM):
    id: int
    session_name: str
    label: str
    phone: str | None
    provider: str
    kind: NumberKind
    bot_enabled: bool
    learning_enabled: bool = True
    status: str
    status_changed_at: datetime


class NumberUpdate(BaseModel):
    kind: NumberKind | None = None
    bot_enabled: bool | None = None
    learning_enabled: bool | None = None


class StageCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    position: int = 0
    is_won: bool = False
    is_lost: bool = False


class StageOut(ORM):
    id: int
    name: str
    position: int
    is_won: bool
    is_lost: bool


class ContactOut(ORM):
    id: int
    chat_id: str
    name: str | None
    phone: str | None


class ConversationOut(ORM):
    id: int
    number_id: int
    contact: ContactOut
    stage_id: int | None
    assigned_to: int | None
    status: str
    unread_count: int
    last_message_at: datetime | None
    last_message_preview: str | None
    first_inbound_at: datetime | None
    first_response_at: datetime | None
    campaign: str | None = None
    bot_active: bool = False
    needs_human: bool = False
    receipt_pending: bool = False
    alias_sent: str | None = None
    alias_shift: str | None = None
    alias_sent_at: datetime | None = None


class ConversationUpdate(BaseModel):
    stage_id: int | None = None
    assigned_to: int | None = None
    status: str | None = Field(default=None, pattern=r"^(open|closed)$")


class MessageOut(ORM):
    id: int
    conversation_id: int
    direction: str
    body: str
    has_media: bool
    media_mimetype: str | None = None
    ack: int
    sent_by: int | None
    is_bot: bool = False
    created_at: datetime


class SendMessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class BotShiftIn(ORM):
    name: str = Field(min_length=1, max_length=40)
    start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    alias: str = Field(default="", max_length=120)


class BotUpdate(BaseModel):
    enabled: bool | None = None
    send_done: bool | None = None
    burst_wait: int | None = Field(default=None, ge=0, le=120)


class BotQueueItem(BaseModel):
    id: int
    conversation_id: int
    contact: ContactOut
    number_id: int
    kind: str
    status: str
    not_before: datetime


class BotAiOut(BaseModel):
    """Estado de la IA. Nunca incluye la clave, ni enmascarada."""

    provider: str  # none | anthropic | deepseek
    model: str
    status: Literal["activa", "sin_clave", "error", "apagada"]
    error: str | None
    retry_at: datetime | None
    learning: bool  # el modo aprendizaje también la usa
    calls_today: int
    tokens_in_today: int
    tokens_out_today: int


class BotOut(BaseModel):
    enabled: bool
    send_done: bool
    burst_wait: int
    max_concurrent: int
    timezone: str
    ai: BotAiOut
    shifts: list[BotShiftIn]
    current_shift: str | None
    queue: list[BotQueueItem]


PhraseIntent = Literal["pide_alias", "comprobante", "saludo", "agradecimiento", "otra_cosa", "reclamo"]


class BotInstructionsIn(BaseModel):
    text: str


class BotVersionOut(BaseModel):
    id: int
    created_at: datetime
    author: str | None
    chars: int
    preview: str


class BotInstructionsOut(BaseModel):
    text: str
    max_chars: int
    versions: list[BotVersionOut]


class BotFaqIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    examples: list[str] = Field(default_factory=list, max_length=200)
    answer: str = Field(min_length=1, max_length=2000)
    active: bool = True
    scope: Scope | None = None  # vacío: queda el que tenía (o "todos")


class BotFaqOut(ORM):
    id: int
    title: str
    examples: list[str]
    answer: str
    active: bool
    scope: Scope


class BotPhraseIn(BaseModel):
    intent: PhraseIntent
    phrase: str = Field(min_length=1, max_length=300)
    scope: Scope = "todos"


class BotPhraseUpdate(BaseModel):
    active: bool


class BotPhraseOut(ORM):
    id: int
    intent: str
    phrase: str
    active: bool
    scope: Scope


class BotTestIn(BaseModel):
    messages: list[Annotated[str, Field(max_length=4000)]] = Field(min_length=1, max_length=20)
    number_kind: NumberKind | None = None  # vacío: solo lo que vale para todos los números


class BotTestOut(BaseModel):
    normalized: str
    intent: str
    source: str
    confidence: float | None
    reason: str
    faq_id: int | None
    faq_title: str | None
    replies: list[str]
    hand_off: str | None
    receipt: bool
    note: str


class BotDecisionOut(BaseModel):
    id: int
    conversation_id: int
    contact: ContactOut
    text: str
    intent: str
    source: str
    confidence: float | None
    reason: str
    faq_title: str | None
    ai_provider: str | None  # solo si se consultó a la IA
    ai_model: str | None
    ai_tokens_in: int | None
    ai_tokens_out: int | None
    corrected_to: str | None
    created_at: datetime


class BotCorrectionIn(BaseModel):
    intent: PhraseIntent | Literal["faq"]
    faq_id: int | None = None


# ---------- modo aprendizaje ----------


LearnFrom = Literal["principal", "publicidad", "ambos"]


class LearningUpdate(BaseModel):
    enabled: bool | None = None
    learn_from: LearnFrom | None = None
    retention_days: int | None = Field(default=None, ge=1, le=730)
    ready_percent: int | None = Field(default=None, ge=1, le=100)
    ready_conversations: int | None = Field(default=None, ge=1, le=100_000)
    use_real_timing: bool | None = None


class LearningCard(BaseModel):
    number_kind: NumberKind
    observed: int  # conversaciones
    agreement: float | None  # 0 a 1; None: todavía no hay con qué comparar
    coverage: float | None  # de los alias que entregó el equipo, cuántos pedidos detectó el bot
    precision: float | None  # de los pedidos que detectó el bot, en cuántos el equipo entregó el alias
    unanswered: int  # ráfagas
    ready: bool  # el umbral se mide sobre todo lo guardado, no sobre el período elegido
    ready_agreement: float | None
    ready_compared: int  # conversaciones con respuesta del equipo
    progress: float


class LearningTiming(ORM):
    number_kind: NumberKind
    shift: str
    seconds_p25: float
    seconds_p50: float
    seconds_p75: float
    cps_p25: float | None
    cps_p50: float | None
    cps_p75: float | None
    samples: int


class LearningJobOut(ORM):
    status: str
    days: int
    done: int
    total: int
    added: int
    error: str | None


class LearningAds(BaseModel):
    """Lo guardado de números de publicidad, que se puede borrar aparte."""

    observations: int
    suggestions: int  # pendientes, incluidas las que todavía no llegan al mínimo para mostrarse


class LearningOut(BaseModel):
    enabled: bool
    learn_from: LearnFrom
    ads: LearningAds
    retention_days: int
    ready_percent: int
    ready_conversations: int
    use_real_timing: bool
    min_samples: int
    ai_enabled: bool
    pending: int
    cards: list[LearningCard]
    timing: list[LearningTiming]
    history: LearningJobOut | None
    improve: LearningJobOut | None


class SuggestionContent(BaseModel):
    phrase: str | None = Field(default=None, max_length=300)
    title: str | None = Field(default=None, max_length=120)
    examples: list[str] | None = Field(default=None, max_length=200)
    answer: str | None = Field(default=None, max_length=2000)


class SuggestionOut(ORM):
    id: int
    type: str
    scope: Scope
    intent: str
    content: SuggestionContent
    support: int
    improved: bool
    created_at: datetime


class SuggestionApprove(SuggestionContent):
    """Lo que venga reemplaza a lo propuesto."""

    scope: Scope | None = None


class DisagreementOut(BaseModel):
    id: int
    conversation_id: int
    contact: ContactOut
    number_kind: NumberKind
    text: str
    intent: str
    would_reply: str
    response: str | None
    gave_alias: bool
    corrected_to: str | None
    created_at: datetime


class HistoryIn(BaseModel):
    days: int = Field(default=90, ge=1, le=730)


class ImprovePreview(BaseModel):
    enabled: bool
    model: str
    groups: int
    records: int
    cost_usd: float | None  # None: no se conoce el precio del modelo


class ClickIn(BaseModel):
    """Lo que manda el script de la landing."""

    fbclid: str | None = Field(default=None, max_length=500)
    fbc: str | None = Field(default=None, max_length=500)
    fbp: str | None = Field(default=None, max_length=200)
    source_url: str | None = Field(default=None, max_length=1000)
    utm_source: str | None = Field(default=None, max_length=160)
    utm_medium: str | None = Field(default=None, max_length=160)
    utm_campaign: str | None = Field(default=None, max_length=160)
    utm_content: str | None = Field(default=None, max_length=160)


class ClickOut(BaseModel):
    code: str


class SaleIn(BaseModel):
    value: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")


class ConversionEventOut(ORM):
    id: int
    conversation_id: int
    event_name: str
    event_id: str
    value: float | None
    currency: str
    original_value: float | None = None
    original_currency: str | None = None
    fx_rate: float | None = None
    status: str
    attempts: int
    response: str | None
    created_at: datetime
    sent_at: datetime | None


class FxRateOut(BaseModel):
    rate: float
    source: str  # dolarapi | cache | fallback
    updated_at: datetime | None
    enabled: bool  # META_CONVERT_TO_USD


class SystemInfoOut(BaseModel):
    waha_dashboard_url: str
    landing_base_url: str = ""
