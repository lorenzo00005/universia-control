"""Analiza las ráfagas de mensajes cuando el cliente deja de escribir y manda la cola del bot (bot_outbox)
como lo haría una persona: espera, visto, "escribiendo" y envío.

Corre dentro del proceso de FastAPI. La cola vive en la base, así que un reinicio no pierde mensajes.
"""
import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.db import SessionLocal
from app.models import BotFaq, BotOutbox, Message, utcnow
from app.services import bot, bot_templates as tpl, bot_timing
from app.services.bot_shifts import current_shift
from app.services.hub import hub
from app.services.ingest import message_event, record_message
from app.services.providers import MessagingProvider, ProviderError, get_provider

log = logging.getLogger("uvicorn.error")

POLL_SECONDS = 1.0
PAUSE_BETWEEN = (2, 6)
CHARS_PER_SECOND = (5, 8)
TYPING_LIMITS = (1.5, 12.0)
RETRY_DISCONNECTED = timedelta(seconds=30)
MAX_THINKING = 4  # ráfagas que se analizan a la vez (la IA puede tardar unos segundos)
MAX_WAIT = timedelta(minutes=45)  # una respuesta más vieja que esto ya no tiene sentido


def max_concurrent() -> int:
    return max(1, get_settings().bot_max_concurrent)


def typing_seconds(text: str, rng: random.Random, speed: tuple[float, float] | None = None) -> float:
    """`speed`: caracteres por segundo reales del equipo, si se están usando."""
    low, high = bot_timing.TYPING_LIMITS if speed else TYPING_LIMITS
    return min(high, max(low, len(text) / rng.uniform(*(speed or CHARS_PER_SECOND))))


@dataclass
class Outgoing:
    item_id: int
    session_name: str
    chat_id: str
    body: str
    provider: MessagingProvider
    speed: tuple[float, float] | None = None


class BotWorker:
    """Reloj, espera, azar, proveedor y ejecución en hilos se inyectan para poder probarlo."""

    def __init__(
        self,
        *,
        limit: int | None = None,
        clock: Callable[[], datetime] = utcnow,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random = random,
        provider_for: Callable = get_provider,
        broadcast: Callable[[dict], Awaitable[None]] = hub.broadcast,
        run: Callable[..., Awaitable] = asyncio.to_thread,
    ) -> None:
        self.limit = limit or max_concurrent()
        self.clock, self.sleep, self.rng = clock, sleep, rng
        self.provider_for, self.broadcast, self.run = provider_for, broadcast, run
        self.active: dict[int, asyncio.Task] = {}
        self.thinking: dict[int, asyncio.Task] = {}
        self.unsupported: set[str] = set()  # funciones que esta versión de WAHA no tiene

    # ---------- ciclo principal ----------

    async def serve(self) -> None:
        recovered = False
        try:
            while True:
                try:
                    if not recovered:
                        await self._emit(await self.run(self._recover))
                        recovered = True
                    await self.tick()
                except Exception:
                    log.exception("Bot: error revisando la cola")
                await self.sleep(POLL_SECONDS)
        finally:
            await self._stop()

    async def _stop(self) -> None:
        tasks = [*self.active.values(), *self.thinking.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def tick(self) -> None:
        """Analiza las ráfagas terminadas y arranca los chats a los que ya les toca, sin pasar el máximo simultáneo."""
        for conversation_id in await self.run(self._bursts, list(self.thinking), MAX_THINKING - len(self.thinking)):
            task = asyncio.create_task(self._think(conversation_id))
            self.thinking[conversation_id] = task
            task.add_done_callback(lambda _, cid=conversation_id: self.thinking.pop(cid, None))
        free = self.limit - len(self.active)
        if free <= 0:
            return
        for conversation_id in await self.run(self._due, list(self.active), free):
            task = asyncio.create_task(self._chat(conversation_id))
            self.active[conversation_id] = task
            task.add_done_callback(lambda _, cid=conversation_id: self.active.pop(cid, None))

    async def _think(self, conversation_id: int) -> None:
        try:
            events = await self.run(self._understand, conversation_id)
        except Exception:
            log.exception("Bot: error analizando la conversación %s", conversation_id)
            try:
                events = await self.run(bot.give_up_burst, conversation_id)
            except Exception:
                log.exception("Bot: no se pudo derivar la conversación %s", conversation_id)
                return
        await self._emit(events)

    async def _chat(self, conversation_id: int) -> None:
        """Manda todo lo que esté listo para una conversación, un mensaje atrás del otro."""
        first = True
        while True:
            if not first:
                if not await self.run(self._due, [], 1, conversation_id):
                    return
                await self.sleep(self.rng.uniform(*PAUSE_BETWEEN))
            out, events = await self.run(self._claim, conversation_id)
            await self._emit(events)
            if out is None:
                return
            try:
                await self._deliver(out, first)
            except ProviderError as exc:
                log.warning("Bot: no se pudo enviar el mensaje %s de la cola: %s", out.item_id, exc)
                await self._emit(await self.run(self._fail, out.item_id, str(exc)))
                return
            except Exception as exc:
                log.exception("Bot: error enviando el mensaje %s de la cola", out.item_id)
                await self._emit(await self.run(self._fail, out.item_id, type(exc).__name__))
                return
            first = False

    async def _deliver(self, out: Outgoing, first: bool) -> None:
        if first:
            await self._optional(out, "send_seen")
        await self._optional(out, "start_typing")
        await self.sleep(typing_seconds(out.body, self.rng, out.speed))
        await self._optional(out, "stop_typing")
        if not await self.run(self._begin_send, out):
            return
        external_id = await self.run(out.provider.send_text, out.session_name, out.chat_id, out.body)
        await self._emit(await self.run(self._sent, out.item_id, external_id))

    async def _optional(self, out: Outgoing, name: str) -> None:
        """Visto y "escribiendo" son un detalle: si WAHA no los tiene o fallan, el mensaje sale igual."""
        if name in self.unsupported:
            return
        try:
            await self.run(getattr(out.provider, name), out.session_name, out.chat_id)
        except Exception as exc:
            if isinstance(exc, AttributeError) or str(exc).startswith(("WAHA 404", "WAHA 405", "WAHA 501")):
                self.unsupported.add(name)
                log.warning("Bot: %s no está disponible, se sigue sin eso", name)
            else:
                log.info("Bot: falló %s: %s", name, exc)

    async def _emit(self, events: list[dict]) -> None:
        for event in events:
            await self.broadcast(event)

    # ---------- base de datos (en un hilo) ----------

    def _bursts(self, busy: list[int], limit: int) -> list[int]:
        if limit <= 0:
            return []
        with SessionLocal() as db:
            return bot.due_bursts(db, self.clock(), busy, limit)

    def _understand(self, conversation_id: int) -> list[dict]:
        return bot.handle_burst(conversation_id, now=self.clock(), rng=self.rng)

    def _due(self, busy: list[int], limit: int, only: int | None = None) -> list[int]:
        """Conversaciones cuyo próximo mensaje ya tiene que salir. El orden dentro del chat se respeta."""
        with SessionLocal() as db:
            heads = select(func.min(BotOutbox.id)).where(BotOutbox.status == "pending").group_by(BotOutbox.conversation_id)
            query = (
                select(BotOutbox.conversation_id)
                .where(BotOutbox.id.in_(heads), BotOutbox.not_before <= self.clock())
                .order_by(BotOutbox.not_before, BotOutbox.id)
            )
            if busy:
                query = query.where(BotOutbox.conversation_id.not_in(busy))
            if only is not None:
                query = query.where(BotOutbox.conversation_id == only)
            return list(db.scalars(query.limit(limit)))

    def _claim(self, conversation_id: int) -> tuple[Outgoing | None, list[dict]]:
        now = self.clock()
        with SessionLocal() as db:
            conversation = bot.lock_conversation(db, conversation_id)
            item = db.scalar(
                select(BotOutbox)
                .where(BotOutbox.conversation_id == conversation_id, BotOutbox.status == "pending")
                .order_by(BotOutbox.id)
                .limit(1)
            )
            if item is None or conversation is None:
                return None, []
            if not bot.is_enabled(db, conversation) or bot.operator_wrote_since(db, item):
                bot.cancel_pending(db, conversation, "el bot ya no atiende esta conversación")
                db.commit()
                return None, []
            if now - bot.as_utc(item.created_at) > MAX_WAIT:
                events = bot.hand_off(db, conversation, "venció esperando para salir")
                db.commit()
                return None, events
            number = conversation.number
            if number.status != "WORKING":
                item.not_before = now + RETRY_DISCONNECTED
                db.commit()
                return None, []

            if item.kind == tpl.FAQ:  # sale tal cual está guardada en este momento
                faq = db.get(BotFaq, item.faq_id)
                if faq is None or not faq.active:
                    events = bot.hand_off(db, conversation, "la pregunta frecuente ya no está activa")
                    db.commit()
                    return None, events
                template = faq.answer
            else:
                template = tpl.TEMPLATES[item.kind][item.variant % len(tpl.TEMPLATES[item.kind])]
            if item.kind == tpl.ALIAS:  # el del turno en que sale, no el de cuando se encoló
                shift = current_shift(db, now)
                if shift is None or not shift.alias.strip():
                    events = bot.hand_off(db, conversation, "no hay alias cargado para este turno")
                    db.commit()
                    return None, events
                item.alias, item.shift = shift.alias.strip(), shift.name
                template = template.replace("{alias}", item.alias)
            item.body = template
            item.status = "typing"
            db.commit()
            real = bot_timing.real_pace(db, number.kind, now)
            return (
                Outgoing(
                    item.id, number.session_name, conversation.contact.chat_id, template, self.provider_for(number),
                    real.speed if real else None,
                ),
                [],
            )

    def _begin_send(self, out: Outgoing) -> bool:
        """Último control antes de mandar: el bot sigue activo y no escribió ningún operador."""
        with SessionLocal() as db:
            item = db.get(BotOutbox, out.item_id)
            conversation = bot.lock_conversation(db, item.conversation_id)
            db.refresh(item)
            if item.status != "typing":
                return False
            if not bot.is_enabled(db, conversation) or bot.operator_wrote_since(db, item):
                bot.cancel_pending(db, conversation, "el bot ya no atiende esta conversación")
                db.commit()
                return False
            item.status = "sending"
            item.started_at = utcnow()
            db.commit()
            return True

    def _sent(self, item_id: int, external_id: str | None) -> list[dict]:
        with SessionLocal() as db:
            for attempt in range(2):
                item = db.get(BotOutbox, item_id)
                conversation = bot.lock_conversation(db, item.conversation_id)
                now = self.clock()
                try:
                    message, _ = record_message(
                        db, conversation, external_id=external_id, direction="out", body=item.body or "",
                        has_media=False, created_at=now, is_bot=True,
                    )
                    message.is_bot = True  # si el aviso de WAHA llegó antes, el mensaje ya existía
                    item.status, item.sent_at = "sent", now
                    if item.kind == tpl.ALIAS:
                        conversation.alias_sent = item.alias
                        conversation.alias_shift = item.shift
                        conversation.alias_sent_at = now
                    db.commit()
                    break
                except IntegrityError:  # el webhook lo guardó en este mismo instante
                    db.rollback()
                    if attempt:
                        raise
            db.refresh(conversation)
            return [message_event(conversation, message)]

    def _fail(self, item_id: int, error: str) -> list[dict]:
        """No se reintenta: WAHA pudo haberlo mandado igual. Sigue una persona."""
        with SessionLocal() as db:
            item = db.get(BotOutbox, item_id)
            conversation = bot.lock_conversation(db, item.conversation_id)
            db.refresh(item)
            if item.status == "sent":
                return []
            item.status, item.error = "failed", error[:300]
            db.flush()
            if bot.is_on(db, conversation):
                events = bot.hand_off(db, conversation, "falló un envío anterior")
            else:  # lo apagaron: no se marca el chat ni sale lo que quedaba
                bot.cancel_pending(db, conversation, "el bot está apagado")
                events = []
            db.commit()
            return events

    def _recover(self) -> list[dict]:
        """Al arrancar: lo que se estaba escribiendo vuelve a la cola; lo que quedó a medio enviar, no."""
        events: list[dict] = []
        with SessionLocal() as db:
            db.execute(update(BotOutbox).where(BotOutbox.status == "typing").values(status="pending"))
            db.commit()
            half_sent = db.scalars(select(BotOutbox).where(BotOutbox.status == "sending")).all()
            pending = [i.id for i in half_sent if not self._already_saved(db, i)]
            for item in half_sent:
                if item.id not in pending:
                    item.status = "sent"
            db.commit()
        for item_id in pending:
            events += self._fail(item_id, "el sistema se reinició durante el envío")
        return events

    @staticmethod
    def _already_saved(db, item: BotOutbox) -> bool:
        return db.scalar(
            select(Message.id).where(
                Message.conversation_id == item.conversation_id, Message.is_bot.is_(True),
                Message.id > item.after_message_id, Message.body == item.body,
            ).limit(1)
        ) is not None
