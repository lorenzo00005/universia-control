"""Tiempos reales del equipo: cuánto tarda en contestar y a qué ritmo escribe, por tipo de número y turno."""
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import BotObservation, BotSettings, BotShadowLog, BotTimingStat
from app.services.bot_shifts import current_shift

MIN_SAMPLES = 30
DELAY_LIMITS = (5.0, 180.0)  # segundos antes de empezar a escribir
TYPING_LIMITS = (2.0, 20.0)  # segundos de "escribiendo" cuando se usa el ritmo real


@dataclass(frozen=True)
class Pace:
    delay: tuple[float, float]
    speed: tuple[float, float] | None  # caracteres por segundo


def percentile(values: Sequence[float], q: float) -> float:
    """Con interpolación lineal. `q` entre 0 y 1."""
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def rebuild(db: Session, now: datetime) -> None:
    rows = db.execute(
        select(BotShadowLog.number_kind, BotShadowLog.shift, BotObservation.seconds, BotObservation.chars)
        .join(BotObservation, BotObservation.log_id == BotShadowLog.id)
        .where(
            BotShadowLog.mode != "activo",  # ahí el equipo contesta después del bot
            BotShadowLog.shift.is_not(None),
            BotObservation.direct.is_(True),
            BotObservation.seconds.is_not(None),
        )
    )
    groups: dict[tuple[str, str], list[tuple[float, int]]] = defaultdict(list)
    for kind, shift, seconds, chars in rows:
        groups[kind, shift].append((seconds, chars or 0))
    db.execute(delete(BotTimingStat))
    for (kind, shift), samples in groups.items():
        seconds = [s for s, _ in samples]
        speeds = [c / max(s, 1.0) for s, c in samples if c]
        stat = BotTimingStat(number_kind=kind, shift=shift, samples=len(samples), updated_at=now)
        for name, q in (("p25", 0.25), ("p50", 0.5), ("p75", 0.75)):
            setattr(stat, f"seconds_{name}", percentile(seconds, q))
            setattr(stat, f"cps_{name}", percentile(speeds, q) if speeds else None)
        db.add(stat)


def _clamp(value: float) -> float:
    return min(DELAY_LIMITS[1], max(DELAY_LIMITS[0], value))


def real_pace(db: Session, number_kind: str, now: datetime) -> Pace | None:
    """Ritmo del equipo para este tipo de número y el turno actual. None: usar las demoras de siempre."""
    config = db.get(BotSettings, 1)
    if config is None or not config.use_real_timing:
        return None
    shift = current_shift(db, now)
    if shift is None:
        return None
    stat = db.scalar(select(BotTimingStat).where(BotTimingStat.number_kind == number_kind, BotTimingStat.shift == shift.name))
    if stat is None or stat.samples < MIN_SAMPLES:
        return None
    speed = (stat.cps_p25, stat.cps_p75) if stat.cps_p25 else None
    return Pace((_clamp(stat.seconds_p25), _clamp(stat.seconds_p75)), speed)
