from collections.abc import Iterator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings

_url = get_settings().database_url
_kwargs: dict = {}
if _url.startswith("sqlite"):
    _kwargs["connect_args"] = {"check_same_thread": False}
    if _url in ("sqlite://", "sqlite:///:memory:"):
        _kwargs["poolclass"] = StaticPool

engine = create_engine(_url, pool_pre_ping=True, **_kwargs)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Columnas agregadas después de que existieran bases en uso (create_all no altera tablas existentes).
EXTRA_COLUMNS: list[tuple[str, str, str]] = [
    ("whatsapp_numbers", "kind", "VARCHAR(20) NOT NULL DEFAULT 'principal'"),
    ("whatsapp_numbers", "bot_enabled", "BOOLEAN NOT NULL DEFAULT FALSE"),
    # Las conversaciones anteriores al bot quedan apagadas: el bot atiende solo las nuevas
    ("conversations", "bot_active", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("conversations", "bot_misses", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "needs_human", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("conversations", "receipt_pending", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("conversations", "alias_sent", "VARCHAR(120)"),
    ("conversations", "alias_shift", "VARCHAR(40)"),
    ("conversations", "alias_sent_at", "TIMESTAMP WITH TIME ZONE"),
    ("messages", "is_bot", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("conversion_events", "original_value", "DOUBLE PRECISION"),
    ("conversion_events", "original_currency", "VARCHAR(3)"),
    ("conversion_events", "fx_rate", "DOUBLE PRECISION"),
    ("click_tracks", "landing_id", "INTEGER"),
    ("landings", "domain", "VARCHAR(200)"),
    ("landings", "link_host", "VARCHAR(200)"),
    ("messages", "media_mimetype", "VARCHAR(100)"),
    ("messages", "media_file", "VARCHAR(200)"),
    ("messages", "kind", "VARCHAR(20)"),
    ("conversations", "bot_burst_from", "INTEGER"),
    ("conversations", "bot_due_at", "TIMESTAMP WITH TIME ZONE"),
    ("bot_settings", "burst_wait", "INTEGER"),
    ("bot_settings", "instructions", "TEXT NOT NULL DEFAULT ''"),
    ("bot_outbox", "faq_id", "INTEGER"),
    ("whatsapp_numbers", "learning_enabled", "BOOLEAN NOT NULL DEFAULT TRUE"),
    ("bot_settings", "learning_enabled", "BOOLEAN NOT NULL DEFAULT TRUE"),
    ("bot_settings", "learning_retention_days", "INTEGER NOT NULL DEFAULT 90"),
    ("bot_settings", "ready_percent", "INTEGER NOT NULL DEFAULT 95"),
    ("bot_settings", "ready_conversations", "INTEGER NOT NULL DEFAULT 200"),
    ("bot_settings", "use_real_timing", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("bot_phrases", "scope", "VARCHAR(12) NOT NULL DEFAULT 'todos'"),
    ("bot_faqs", "scope", "VARCHAR(12) NOT NULL DEFAULT 'todos'"),
    ("bot_settings", "learn_from", "VARCHAR(12) NOT NULL DEFAULT 'principal'"),
    ("bot_decisions", "ai_provider", "VARCHAR(20)"),
    ("bot_decisions", "ai_model", "VARCHAR(80)"),
    ("bot_decisions", "ai_tokens_in", "INTEGER"),
    ("bot_decisions", "ai_tokens_out", "INTEGER"),
]

# Índices agregados después (create_all tampoco los crea en tablas que ya existen)
EXTRA_INDEXES: list[tuple[str, set[str], str]] = [
    ("messages", {"conversation_id", "created_at"}, "CREATE INDEX IF NOT EXISTS ix_messages_conversation_created ON messages (conversation_id, created_at)"),
    ("bot_phrases", {"normalized", "scope"}, "CREATE UNIQUE INDEX IF NOT EXISTS uq_bot_phrases_normalized_scope ON bot_phrases (normalized, scope)"),
]


def add_missing_columns(bind: Engine = engine) -> None:
    """Agrega columnas nuevas sin tocar los datos (ALTER TABLE ... ADD COLUMN IF NOT EXISTS)."""
    with bind.begin() as conn:
        if conn.dialect.name == "postgresql":
            for table, column, ddl in EXTRA_COLUMNS:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {ddl}"))
            # La frase era única a secas; ahora lo es dentro de cada alcance (uq_bot_phrases_normalized_scope)
            conn.execute(text("ALTER TABLE bot_phrases DROP CONSTRAINT IF EXISTS bot_phrases_normalized_key"))
            for _, _, ddl in EXTRA_INDEXES:
                conn.execute(text(ddl))
            return
        # SQLite (tests/desarrollo) no soporta IF NOT EXISTS en ADD COLUMN: se chequea antes
        insp = inspect(conn)
        for table, column, ddl in EXTRA_COLUMNS:
            if insp.has_table(table) and column not in {c["name"] for c in insp.get_columns(table)}:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
        insp.clear_cache()
        for table, columns, ddl in EXTRA_INDEXES:
            if insp.has_table(table) and columns <= {c["name"] for c in insp.get_columns(table)}:
                conn.execute(text(ddl))
