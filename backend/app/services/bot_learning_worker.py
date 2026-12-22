"""Corre el modo aprendizaje en segundo plano, aparte del worker que manda mensajes.

No recibe el proveedor de WhatsApp ni el canal de eventos: no tiene con qué mandar ni avisar nada.
"""
import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from app.db import SessionLocal
from app.models import utcnow
from app.services import bot_learning, bot_suggestions

log = logging.getLogger("uvicorn.error")

POLL_SECONDS = 2.0
OBSERVE_EVERY = timedelta(minutes=5)
CLEAN_EVERY = timedelta(days=1)


class LearningWorker:
    """Reloj, espera, azar, IA y ejecución en hilos se inyectan para poder probarlo."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] = utcnow,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random = random,
        classify: Callable | None = None,
        ask: Callable | None = None,
        run: Callable[..., Awaitable] = asyncio.to_thread,
    ) -> None:
        self.clock, self.sleep, self.rng, self.classify, self.ask, self.run = clock, sleep, rng, classify, ask, run
        self.observed_at: datetime | None = None
        self.cleaned_at: datetime | None = None

    async def serve(self) -> None:
        recovered = False
        while True:
            try:
                if not recovered:
                    await self.run(self._recover)
                    recovered = True
                await self.tick()
            except Exception:
                log.exception("Aprendizaje: error en la tarea")
            await self.sleep(POLL_SECONDS)

    async def tick(self) -> None:
        await self.run(self._shadows)
        now = self.clock()
        if self.cleaned_at is None or now - self.cleaned_at >= CLEAN_EVERY:
            self.cleaned_at = now
            await self.run(bot_learning.apply_retention, now)
        finished = await self.run(self._history)
        if finished or self.observed_at is None or now - self.observed_at >= OBSERVE_EVERY:
            self.observed_at = now
            while await self.run(bot_learning.observe, now) == bot_learning.OBSERVE_BATCH:
                await self.run(self._shadows)
            await self.run(self._summarize, now)
        await self.run(self._improve)

    # ---------- en un hilo ----------

    @staticmethod
    def _recover() -> None:
        """Un pedido a la IA cortado por un reinicio no se repite solo: cuesta plata. El historial sí sigue."""
        with SessionLocal() as db:
            job = bot_learning.job(db, bot_suggestions.AI_JOB)
            interrupted = job is not None and job.status == "corriendo"
        if interrupted:
            bot_learning.set_job(bot_suggestions.AI_JOB, "error", "El sistema se reinició. No se cambió nada.")

    def _shadows(self) -> None:
        with SessionLocal() as db:
            due = bot_learning.due_shadows(db, self.clock())
        for conversation_id in due:
            try:
                bot_learning.shadow_burst(conversation_id, now=self.clock(), rng=self.rng, classify=self.classify)
            except Exception:
                log.exception("Aprendizaje: error analizando la conversación %s", conversation_id)
                bot_learning.drop_shadow(conversation_id)

    def _history(self) -> bool:
        """Un lote por vuelta. True si terminó recién."""
        with SessionLocal() as db:
            job = bot_learning.job(db, bot_learning.HISTORY)
            if job is None or job.status != "corriendo":
                return False
        try:
            return not bot_learning.history_step(self.clock())
        except Exception as exc:
            log.exception("Aprendizaje: error analizando el historial")
            bot_learning.set_job(bot_learning.HISTORY, "error", f"Se cortó ({type(exc).__name__}). Se puede reanudar.")
            return False

    @staticmethod
    def _summarize(now: datetime) -> None:
        with SessionLocal() as db:
            bot_suggestions.refresh(db)
        bot_learning.refresh_timing(now)

    def _improve(self) -> None:
        with SessionLocal() as db:
            job = bot_learning.job(db, bot_suggestions.AI_JOB)
            if job is None or job.status != "corriendo":
                return
        bot_suggestions.improve(self.ask)
