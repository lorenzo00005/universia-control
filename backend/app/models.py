from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    hashed_password: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="operator")  # admin | operator
    is_active: Mapped[bool] = mapped_column(default=True)


class WhatsAppNumber(Base):
    __tablename__ = "whatsapp_numbers"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_name: Mapped[str] = mapped_column(String(60), unique=True)
    label: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(40), default=None)
    provider: Mapped[str] = mapped_column(String(20), default="waha")  # waha | cloud_api (futuro)
    kind: Mapped[str] = mapped_column(String(20), default="principal")  # publicidad | principal
    bot_enabled: Mapped[bool] = mapped_column(default=False)
    learning_enabled: Mapped[bool] = mapped_column(default=True)  # el modo aprendizaje observa este número
    status: Mapped[str] = mapped_column(String(30), default="STOPPED")
    status_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SessionEvent(Base):
    """Historial de estados de sesión: base del monitoreo de caídas."""

    __tablename__ = "session_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    number_id: Mapped[int] = mapped_column(ForeignKey("whatsapp_numbers.id"), index=True)
    status: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PipelineStage(Base):
    __tablename__ = "pipeline_stages"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    is_won: Mapped[bool] = mapped_column(default=False)
    is_lost: Mapped[bool] = mapped_column(default=False)


class Contact(Base):
    __tablename__ = "contacts"
    __table_args__ = (UniqueConstraint("number_id", "chat_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    number_id: Mapped[int] = mapped_column(ForeignKey("whatsapp_numbers.id"), index=True)
    chat_id: Mapped[str] = mapped_column(String(80))
    name: Mapped[str | None] = mapped_column(String(160), default=None)
    phone: Mapped[str | None] = mapped_column(String(40), default=None)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(primary_key=True)
    number_id: Mapped[int] = mapped_column(ForeignKey("whatsapp_numbers.id"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"), unique=True)
    stage_id: Mapped[int | None] = mapped_column(ForeignKey("pipeline_stages.id"), default=None)
    assigned_to: Mapped[int | None] = mapped_column(ForeignKey("users.id"), default=None)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | closed
    unread_count: Mapped[int] = mapped_column(default=0)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_message_preview: Mapped[str | None] = mapped_column(String(200), default=None)
    # Base para reportes y Meta CAPI
    first_inbound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    first_response_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    ctwa_clid: Mapped[str | None] = mapped_column(String(300), default=None)
    campaign: Mapped[str | None] = mapped_column(String(160), default=None)
    # Bot de atención. Las conversaciones que ya existían al agregarlo quedan con bot_active apagado.
    bot_active: Mapped[bool] = mapped_column(default=True)
    bot_misses: Mapped[int] = mapped_column(default=0)  # mensajes seguidos que no entendió
    needs_human: Mapped[bool] = mapped_column(default=False)
    receipt_pending: Mapped[bool] = mapped_column(default=False)  # mandó un comprobante sin revisar
    alias_sent: Mapped[str | None] = mapped_column(String(120), default=None)
    alias_shift: Mapped[str | None] = mapped_column(String(40), default=None)
    alias_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # Ráfaga sin analizar: desde qué mensaje y cuándo se analiza si el cliente no escribe más
    bot_burst_from: Mapped[int | None] = mapped_column(default=None)
    bot_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    contact: Mapped[Contact] = relationship(lazy="joined")
    number: Mapped[WhatsAppNumber] = relationship(lazy="joined")


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_conversation_created", "conversation_id", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    external_id: Mapped[str | None] = mapped_column(String(200), unique=True, default=None)
    direction: Mapped[str] = mapped_column(String(3))  # in | out
    body: Mapped[str] = mapped_column(Text, default="")
    has_media: Mapped[bool] = mapped_column(default=False)
    # Adjunto guardado por el backend (WAHA borra sus copias a los pocos minutos)
    media_mimetype: Mapped[str | None] = mapped_column(String(100), default=None)
    media_file: Mapped[str | None] = mapped_column(String(200), default=None)
    kind: Mapped[str | None] = mapped_column(String(20), default=None)  # location | contact | sticker | audio (None: el resto)
    ack: Mapped[int] = mapped_column(default=0)
    sent_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), default=None)
    is_bot: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    conversation: Mapped[Conversation] = relationship()


class BotSettings(Base):
    """Configuración general del bot (una sola fila, id=1)."""

    __tablename__ = "bot_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    enabled: Mapped[bool] = mapped_column(default=False)
    send_done: Mapped[bool] = mapped_column(default=True)  # avisar "listo" al marcar la venta
    burst_wait: Mapped[int | None] = mapped_column(default=None)  # segundos; vacío = BOT_BURST_WAIT
    instructions: Mapped[str] = mapped_column(Text, default="")  # contexto del negocio para la IA
    # Modo aprendizaje
    learning_enabled: Mapped[bool] = mapped_column(default=True)
    learn_from: Mapped[str] = mapped_column(String(12), default="principal")  # principal | publicidad | ambos
    learning_retention_days: Mapped[int] = mapped_column(default=90)
    ready_percent: Mapped[int] = mapped_column(default=95)  # umbral de "listo para encender"
    ready_conversations: Mapped[int] = mapped_column(default=200)
    use_real_timing: Mapped[bool] = mapped_column(default=False)


class BotInstructionVersion(Base):
    """Últimas versiones guardadas de las instrucciones."""

    __tablename__ = "bot_instruction_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BotPhrase(Base):
    """Frase que identifica una intención. Se cargan solas la primera vez y se editan en el panel."""

    __tablename__ = "bot_phrases"
    # La misma frase puede significar otra cosa en un número de publicidad y en uno principal
    __table_args__ = (Index("uq_bot_phrases_normalized_scope", "normalized", "scope", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    intent: Mapped[str] = mapped_column(String(20), index=True)
    phrase: Mapped[str] = mapped_column(String(300))
    normalized: Mapped[str] = mapped_column(String(300))
    scope: Mapped[str] = mapped_column(String(12), default="todos")  # todos | publicidad | principal
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BotFaq(Base):
    """Pregunta frecuente. La respuesta se manda tal cual la escribió el administrador."""

    __tablename__ = "bot_faqs"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    examples: Mapped[list] = mapped_column(JSON, default=list)
    answer: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(String(12), default="todos")  # todos | publicidad | principal
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BotDecision(Base):
    """Registro de lo que el bot entendió en cada ráfaga (se conservan las últimas 100)."""

    __tablename__ = "bot_decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    text: Mapped[str] = mapped_column(Text, default="")
    intent: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(10))  # regla | ia | nada
    confidence: Mapped[float | None] = mapped_column(default=None)
    reason: Mapped[str] = mapped_column(String(400), default="")
    faq_id: Mapped[int | None] = mapped_column(default=None)  # sin clave foránea: la pregunta se puede borrar
    # Solo si se llamó a la IA
    ai_provider: Mapped[str | None] = mapped_column(String(20), default=None)
    ai_model: Mapped[str | None] = mapped_column(String(80), default=None)
    ai_tokens_in: Mapped[int | None] = mapped_column(default=None)
    ai_tokens_out: Mapped[int | None] = mapped_column(default=None)
    corrected_to: Mapped[str | None] = mapped_column(String(20), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BotAiUsage(Base):
    """Consumo de la IA por día (hora local del bot): bot, aprendizaje y "Probar"."""

    __tablename__ = "bot_ai_usage"
    __table_args__ = (UniqueConstraint("day", "provider", "model"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[str] = mapped_column(String(10))  # AAAA-MM-DD
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(80))
    calls: Mapped[int] = mapped_column(default=0)
    tokens_in: Mapped[int] = mapped_column(default=0)
    tokens_out: Mapped[int] = mapped_column(default=0)


class BotShift(Base):
    """Alias que se entrega en cada turno. Si inicio > fin, el turno cruza la medianoche."""

    __tablename__ = "bot_shifts"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    start: Mapped[str] = mapped_column(String(5))  # HH:MM
    end: Mapped[str] = mapped_column(String(5))  # HH:MM, no incluida
    alias: Mapped[str] = mapped_column(String(120), default="")


class BotOutbox(Base):
    """Cola de mensajes del bot. Vive en la base para no perderse al reiniciar."""

    __tablename__ = "bot_outbox"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # saludo | alias | revisar | no_entendi | listo | faq
    faq_id: Mapped[int | None] = mapped_column(default=None)  # solo kind=faq
    variant: Mapped[int] = mapped_column(default=0)
    body: Mapped[str | None] = mapped_column(Text, default=None)  # se completa al salir
    alias: Mapped[str | None] = mapped_column(String(120), default=None)
    shift: Mapped[str | None] = mapped_column(String(40), default=None)
    # pending -> typing -> sending -> sent | cancelled | failed
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)
    not_before: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    after_message_id: Mapped[int] = mapped_column(default=0)  # último mensaje del chat al encolar
    error: Mapped[str | None] = mapped_column(String(300), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class BotShadowQueue(Base):
    """Ráfagas por observar. Va aparte para no tocar la conversación (bot_burst_from y bot_due_at son del bot)."""

    __tablename__ = "bot_shadow_queue"

    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), primary_key=True)
    first_message_id: Mapped[int] = mapped_column()
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class BotShadowLog(Base):
    """Modo aprendizaje: qué entendió (o habría entendido) el bot en cada ráfaga. Textos ya enmascarados."""

    __tablename__ = "bot_shadow_log"
    __table_args__ = (
        UniqueConstraint("conversation_id", "first_message_id"),
        Index("ix_bot_shadow_log_created_kind", "created_at", "number_kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    number_id: Mapped[int] = mapped_column(ForeignKey("whatsapp_numbers.id"))
    number_kind: Mapped[str] = mapped_column(String(20))  # copia: el tipo del número puede cambiar después
    first_message_id: Mapped[int] = mapped_column()
    last_message_id: Mapped[int] = mapped_column()
    text: Mapped[str] = mapped_column(String(500), default="")
    intent: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(10))  # regla | ia | nada | historial
    faq_id: Mapped[int | None] = mapped_column(default=None)  # sin clave foránea: la pregunta se puede borrar
    confidence: Mapped[float | None] = mapped_column(default=None)
    would_reply: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[str] = mapped_column(String(10))  # sombra | activo | historial
    shift: Mapped[str | None] = mapped_column(String(40), default=None)
    corrected_to: Mapped[str | None] = mapped_column(String(20), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # hora del último mensaje de la ráfaga


class BotObservation(Base):
    """Qué hizo el equipo después de cada ráfaga observada."""

    __tablename__ = "bot_observations"

    id: Mapped[int] = mapped_column(primary_key=True)
    log_id: Mapped[int] = mapped_column(ForeignKey("bot_shadow_log.id", ondelete="CASCADE"), unique=True)
    response: Mapped[str | None] = mapped_column(String(300), default=None)
    operator_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), default=None)  # None: desde el teléfono
    seconds: Mapped[float | None] = mapped_column(default=None)
    chars: Mapped[int | None] = mapped_column(default=None)
    gave_alias: Mapped[bool] = mapped_column(default=False)
    # El cliente no volvió a escribir antes de la respuesta: es la respuesta a esta ráfaga y no a una posterior
    direct: Mapped[bool] = mapped_column(default=True)
    result: Mapped[str] = mapped_column(String(15), index=True)  # coincide | desacuerdo | sin_respuesta
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BotSuggestion(Base):
    """Mejora propuesta. No se aplica hasta que la aprueba un administrador."""

    __tablename__ = "bot_suggestions"
    __table_args__ = (UniqueConstraint("type", "scope", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(10))  # frase | faq
    scope: Mapped[str] = mapped_column(String(12))  # todos | publicidad | principal
    intent: Mapped[str] = mapped_column(String(20))
    key: Mapped[str] = mapped_column(String(500))  # texto normalizado que la identifica: rechazada, no vuelve
    content: Mapped[dict] = mapped_column(JSON, default=dict)  # {phrase} o {title, examples, answer}
    support: Mapped[int] = mapped_column(default=0)  # conversaciones que la respaldan
    examples: Mapped[list] = mapped_column(JSON, default=list)  # ids de bot_shadow_log
    improved: Mapped[bool] = mapped_column(default=False)  # la redactó la IA: el recálculo no la pisa
    merged_into: Mapped[int | None] = mapped_column(default=None)  # la IA la juntó con otra
    status: Mapped[str] = mapped_column(String(10), default="pendiente", index=True)  # pendiente | aprobada | rechazada
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), default=None)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BotTimingStat(Base):
    """Tiempos reales del equipo. La tarea de aprendizaje la rehace entera."""

    __tablename__ = "bot_timing_stats"
    __table_args__ = (UniqueConstraint("number_kind", "shift"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    number_kind: Mapped[str] = mapped_column(String(20))
    shift: Mapped[str] = mapped_column(String(40))
    seconds_p25: Mapped[float] = mapped_column()
    seconds_p50: Mapped[float] = mapped_column()
    seconds_p75: Mapped[float] = mapped_column()
    cps_p25: Mapped[float | None] = mapped_column(default=None)  # caracteres por segundo
    cps_p50: Mapped[float | None] = mapped_column(default=None)
    cps_p75: Mapped[float | None] = mapped_column(default=None)
    samples: Mapped[int] = mapped_column(default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BotLearningJob(Base):
    """Trabajo en segundo plano que pide el administrador. Uno por tipo; el avance queda guardado para reanudar."""

    __tablename__ = "bot_learning_jobs"

    kind: Mapped[str] = mapped_column(String(10), primary_key=True)  # historial | ia
    status: Mapped[str] = mapped_column(String(10), default="corriendo")  # corriendo | pausado | terminado | error
    days: Mapped[int] = mapped_column(default=90)
    cursor: Mapped[int] = mapped_column(default=0)  # última conversación terminada
    done: Mapped[int] = mapped_column(default=0)
    total: Mapped[int] = mapped_column(default=0)
    added: Mapped[int] = mapped_column(default=0)  # ráfagas anotadas o sugerencias mejoradas
    error: Mapped[str | None] = mapped_column(String(300), default=None)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ClickTrack(Base):
    """Clic en la landing: guarda los datos que Meta necesita para atribuir la venta al anuncio."""

    __tablename__ = "click_tracks"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(12), unique=True, index=True)
    fbclid: Mapped[str | None] = mapped_column(String(500), default=None)
    fbc: Mapped[str | None] = mapped_column(String(500), default=None)
    fbp: Mapped[str | None] = mapped_column(String(200), default=None)
    client_ip: Mapped[str | None] = mapped_column(String(64), default=None)
    user_agent: Mapped[str | None] = mapped_column(String(500), default=None)
    source_url: Mapped[str | None] = mapped_column(String(1000), default=None)
    utm_source: Mapped[str | None] = mapped_column(String(160), default=None)
    utm_medium: Mapped[str | None] = mapped_column(String(160), default=None)
    utm_campaign: Mapped[str | None] = mapped_column(String(160), default=None)
    utm_content: Mapped[str | None] = mapped_column(String(160), default=None)
    landing_id: Mapped[int | None] = mapped_column(ForeignKey("landings.id"), index=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ConversationAttribution(Base):
    """Une una conversación con el clic de la landing que la originó."""

    __tablename__ = "conversation_attributions"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), unique=True)
    click_id: Mapped[int] = mapped_column(ForeignKey("click_tracks.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ConversionEvent(Base):
    """Evento enviado (o por enviar) a la Conversions API de Meta."""

    __tablename__ = "conversion_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    event_name: Mapped[str] = mapped_column(String(40), default="Purchase")
    event_id: Mapped[str] = mapped_column(String(80), unique=True)
    value: Mapped[float | None] = mapped_column(default=None)
    currency: Mapped[str] = mapped_column(String(3), default="ARS")
    # Auditoría de la conversión: lo que cargó el operador y la cotización usada (None si no se convirtió)
    original_value: Mapped[float | None] = mapped_column(default=None)
    original_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    fx_rate: Mapped[float | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | sent | failed | not_configured
    attempts: Mapped[int] = mapped_column(default=0)
    response: Mapped[str | None] = mapped_column(Text, default=None)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class Landing(Base):
    """Página pública (/l/<slug>) que lleva al cliente a WhatsApp, con su propio diseño y Pixel."""

    __tablename__ = "landings"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    domain: Mapped[str | None] = mapped_column(String(200), index=True, default=None)  # link propio (host), único
    # Link automático (servicio landing-links): <ruta>.<tu-red>.ts.net cuando el nodo está activo
    link_host: Mapped[str | None] = mapped_column(String(200), default=None)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | paused
    wa_message: Mapped[str] = mapped_column(String(500), default="Hola, quiero más información. Código: {ref}")
    auto_redirect: Mapped[bool] = mapped_column(default=False)
    redirect_seconds: Mapped[int] = mapped_column(default=5)
    all_numbers: Mapped[bool] = mapped_column(default=True)
    meta_pixel_id: Mapped[str | None] = mapped_column(String(40), default=None)
    meta_access_token: Mapped[str | None] = mapped_column(String(500), default=None)
    meta_test_event_code: Mapped[str | None] = mapped_column(String(60), default=None)
    design: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class LandingNumber(Base):
    """Números que pueden recibir los clics de una landing (si no usa 'todos los números')."""

    __tablename__ = "landing_numbers"
    __table_args__ = (UniqueConstraint("landing_id", "number_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    landing_id: Mapped[int] = mapped_column(ForeignKey("landings.id", ondelete="CASCADE"), index=True)
    number_id: Mapped[int] = mapped_column(ForeignKey("whatsapp_numbers.id", ondelete="CASCADE"))


class LandingEvent(Base):
    """Visitas y clics al botón de cada landing, para las métricas."""

    __tablename__ = "landing_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    landing_id: Mapped[int] = mapped_column(ForeignKey("landings.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # view | click
    number_id: Mapped[int | None] = mapped_column(ForeignKey("whatsapp_numbers.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
