"""Llamadas al proveedor de IA (Anthropic o DeepSeek). Es el único lugar que sale a internet con textos del bot.

Sin reintentos. Si el proveedor falla, la IA queda en pausa un rato cada vez más largo (con tope) y el bot sigue
con las reglas. La pausa vive en memoria: reiniciar el backend, por ejemplo al cambiar la clave, la borra.
"""
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.db import SessionLocal
from app.models import BotAiUsage, utcnow
from app.services.bot_shifts import bot_zone

log = logging.getLogger("uvicorn.error")

NONE, ANTHROPIC, DEEPSEEK = "none", "anthropic", "deepseek"
DEEPSEEK_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-flash"  # el más barato de chat según api-docs.deepseek.com (diciembre 2026)

ACTIVE, NO_KEY, PAUSED, OFF = "activa", "sin_clave", "error", "apagada"

FIRST_PAUSE = timedelta(minutes=1)
MAX_PAUSE = timedelta(hours=1)
SHORT_ANSWER = 4096  # tokens


@dataclass(frozen=True)
class Provider:
    name: str
    model: str = ""
    key: str = ""
    base_url: str = ""

    @property
    def ready(self) -> bool:
        return self.name != NONE and bool(self.key)

    def __repr__(self) -> str:  # la clave no puede terminar en un log
        return f"Provider({self.name}, {self.model})"


@dataclass(frozen=True)
class AiCall:
    """Una llamada hecha, haya salido bien o no."""

    provider: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass(frozen=True)
class Completion:
    text: str
    finished: bool  # False: se cortó antes de terminar
    call: AiCall


class AiError(Exception):
    """El proveedor no respondió bien. `reason` se muestra en el panel: nunca lleva la clave ni textos."""

    def __init__(self, reason: str, call: AiCall | None = None) -> None:
        super().__init__(reason)
        self.reason, self.call = reason, call


class AiUnavailable(AiError):
    """No se llamó: no hay clave o está en pausa."""


# ---------- proveedor ----------


def current() -> Provider:
    settings = get_settings()
    anthropic_key, deepseek_key = settings.anthropic_api_key.strip(), settings.deepseek_api_key.strip()
    name = settings.bot_ai_provider.strip().lower()
    if not name:
        name = ANTHROPIC if anthropic_key else DEEPSEEK if deepseek_key else NONE
    if name == ANTHROPIC:
        return Provider(ANTHROPIC, settings.bot_model, anthropic_key)
    if name == DEEPSEEK:
        return Provider(
            DEEPSEEK, settings.deepseek_model.strip() or DEEPSEEK_MODEL, deepseek_key,
            (settings.deepseek_base_url.strip() or DEEPSEEK_URL).rstrip("/"),
        )
    if name != NONE:
        log.error("BOT_AI_PROVIDER inválido: tiene que ser none, anthropic o deepseek. La IA queda apagada")
    return Provider(NONE)


# ---------- pausa por error ----------


class Breaker:
    def __init__(self, clock: Callable[[], datetime] = utcnow) -> None:
        self.clock, self._lock = clock, threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.failures, self.reason = 0, ""
        self.until: datetime | None = None
        self._failed_at: datetime | None = None
        self._probe_until: datetime | None = None

    def enter(self, timeout: float) -> datetime:
        """Permiso para llamar. Después de una pausa deja pasar una sola llamada de prueba."""
        with self._lock:
            now = self.clock()
            if self.failures:
                if now < self.until or (self._probe_until and now < self._probe_until):
                    raise AiUnavailable(f"IA en pausa: {self.reason}")
                self._probe_until = now + timedelta(seconds=timeout + 5)
            return now

    def fail(self, reason: str, started: datetime) -> None:
        with self._lock:
            if self._failed_at and started < self._failed_at:
                return  # salió antes de la falla que ya se contó
            now = self.clock()
            pause = min(MAX_PAUSE, FIRST_PAUSE * 2 ** min(self.failures, 10))
            self.failures += 1
            self.reason, self.until, self._failed_at, self._probe_until = reason, now + pause, now, None
        log.error("Bot: IA desactivada por %d minutos (%s). El bot sigue con reglas", pause.total_seconds() // 60, reason)

    def ok(self, started: datetime) -> None:
        with self._lock:
            if self.failures and not (self._failed_at and started < self._failed_at):
                self.reset()
                log.info("Bot: la IA volvió a responder")


breaker = Breaker()


def status() -> dict:
    """Estado para el panel, sin nada de la clave."""
    provider = current()
    if provider.name == NONE:
        state = OFF if get_settings().bot_ai_provider.strip() else NO_KEY
    else:
        state = NO_KEY if not provider.ready else PAUSED if breaker.failures else ACTIVE
    paused = state == PAUSED
    return {
        "provider": provider.name, "model": provider.model, "status": state,
        "error": breaker.reason if paused else None, "retry_at": breaker.until if paused else None,
    }


# ---------- consumo ----------


def _today() -> str:
    return utcnow().astimezone(bot_zone()).date().isoformat()


def _count(call: AiCall) -> None:
    """Suma los tokens del día. En su propia transacción; si falla, la clasificación sigue."""
    day = _today()
    add = (
        update(BotAiUsage)
        .where(BotAiUsage.day == day, BotAiUsage.provider == call.provider, BotAiUsage.model == call.model)
        .values(
            calls=BotAiUsage.calls + 1, tokens_in=BotAiUsage.tokens_in + call.tokens_in,
            tokens_out=BotAiUsage.tokens_out + call.tokens_out,
        )
        .execution_options(synchronize_session=False)
    )
    try:
        with SessionLocal() as db:
            if not db.execute(add).rowcount:
                try:
                    db.add(BotAiUsage(
                        day=day, provider=call.provider, model=call.model, calls=1,
                        tokens_in=call.tokens_in, tokens_out=call.tokens_out,
                    ))
                    db.commit()
                    return
                except IntegrityError:  # otra llamada creó la fila en este instante
                    db.rollback()
                    db.execute(add)
            db.commit()
    except Exception:
        log.exception("Bot: no se pudo anotar el consumo de la IA")


def usage_today(db) -> dict:
    rows = db.scalars(select(BotAiUsage).where(BotAiUsage.day == _today())).all()
    return {k: sum(getattr(r, k) for r in rows) for k in ("calls", "tokens_in", "tokens_out")}


# ---------- llamadas ----------


def complete(system: str, user: str, schema: dict, *, example: dict, max_tokens: int, timeout: float) -> Completion:
    """Una respuesta en JSON. `user` ya tiene que venir sanitizado (bot_privacy.sanitize)."""
    provider = current()
    if not provider.ready:
        raise AiUnavailable("no hay IA configurada")
    started = breaker.enter(timeout)
    try:
        if provider.name == ANTHROPIC:
            done = _ask_anthropic(provider, system, user, schema, max_tokens, timeout)
        else:
            done = _ask_deepseek(provider, system, user, example, max_tokens, timeout)
    except Exception as exc:
        error = exc if isinstance(exc, AiError) else AiError(f"error inesperado ({type(exc).__name__})")
        breaker.fail(error.reason, started)
        raise AiError(error.reason, AiCall(provider.name, provider.model)) from None
    breaker.ok(started)
    _count(done.call)
    return done


def _http_reason(code: int, detail: str = "") -> str:
    if code == 402 or "credit balance" in detail.lower():
        return "saldo insuficiente"
    if code in (401, 403):
        return "el proveedor rechazó la clave"
    if code == 429:
        return "demasiados pedidos (HTTP 429)"
    return f"el proveedor devolvió un error (HTTP {code})"


def _anthropic(key: str, timeout: float):
    import anthropic

    # Sin reintentos: el timeout es el máximo real que se espera
    return anthropic.Anthropic(api_key=key, timeout=timeout, max_retries=0)


def _ask_anthropic(provider: Provider, system: str, user: str, schema: dict, max_tokens: int, timeout: float) -> Completion:
    import anthropic

    request = {
        "model": provider.model,
        "max_tokens": max_tokens,
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": user}],
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}},
    }
    try:
        messages = _anthropic(provider.key, timeout).messages
        if max_tokens <= SHORT_ANSWER:
            response = messages.create(**request)
        else:  # las respuestas largas van por streaming para que no se corte la conexión
            with messages.stream(**request) as stream:
                response = stream.get_final_message()
    except (anthropic.APITimeoutError, httpx.TimeoutException, TimeoutError):
        raise AiError("el proveedor tardó demasiado") from None
    except anthropic.APIStatusError as exc:
        raise AiError(_http_reason(exc.status_code, str(exc))) from None
    except anthropic.APIConnectionError:
        raise AiError("no se pudo conectar con el proveedor") from None
    usage = response.usage
    tokens_in = sum(
        getattr(usage, name, 0) or 0 for name in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    )
    text = next((b.text for b in reversed(response.content) if b.type == "text"), "")
    call = AiCall(provider.name, provider.model, tokens_in, usage.output_tokens or 0)
    return Completion(text, response.stop_reason == "end_turn", call)


def _http_client(timeout: float) -> httpx.Client:
    return httpx.Client(timeout=timeout)


def _ask_deepseek(provider: Provider, system: str, user: str, example: dict, max_tokens: int, timeout: float) -> Completion:
    """API compatible con OpenAI. El modo JSON pide la palabra "json" y un ejemplo en las instrucciones."""
    request = {
        "model": provider.model,
        "messages": [
            {
                "role": "system",
                "content": f"{system}\n\nRespondé únicamente con un objeto json con estas mismas claves, sin nada más. "
                f"Ejemplo de formato:\n{json.dumps(example, ensure_ascii=False)}",
            },
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
        "thinking": {"type": "disabled"},  # viene prendido y para clasificar solo suma costo y demora
        "temperature": 0,
        "max_tokens": max_tokens,
        "stream": False,
    }
    deadline = time.monotonic() + timeout  # el de httpx es por lectura, y con carga DeepSeek manda líneas vacías
    body = b""
    try:
        with _http_client(timeout) as client, client.stream(
            "POST", f"{provider.base_url}/chat/completions", json=request, headers={"Authorization": f"Bearer {provider.key}"}
        ) as response:
            if response.status_code != 200:
                raise AiError(_http_reason(response.status_code))
            for chunk in response.iter_bytes():
                body += chunk
                if time.monotonic() > deadline:
                    raise AiError("el proveedor tardó demasiado")
    except httpx.TimeoutException:
        raise AiError("el proveedor tardó demasiado") from None
    except httpx.HTTPError:
        raise AiError("no se pudo conectar con el proveedor") from None
    try:
        data = json.loads(body)
        choice, usage = data["choices"][0], data.get("usage") or {}
        call = AiCall(
            provider.name, provider.model, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
        )
        return Completion(choice["message"].get("content") or "", choice.get("finish_reason") == "stop", call)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise AiError("el proveedor devolvió una respuesta ilegible") from None
