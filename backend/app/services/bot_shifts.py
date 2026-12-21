"""Turnos del alias. La hora de fin no está incluida (07:00-15:00 llega hasta las 14:59)."""
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import BotShift

log = logging.getLogger("uvicorn.error")
DEFAULT_TIMEZONE = "America/Argentina/Buenos_Aires"
DEFAULT_SHIFTS = [("mañana", "07:00", "15:00"), ("tarde", "15:00", "23:00"), ("noche", "23:00", "07:00")]


def bot_zone() -> ZoneInfo:
    name = get_settings().bot_timezone.strip() or DEFAULT_TIMEZONE
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        log.error("BOT_TIMEZONE inválida: %r. Se usa %s", name, DEFAULT_TIMEZONE)
        return ZoneInfo(DEFAULT_TIMEZONE)


def minutes(hhmm: str) -> int:
    hour, minute = hhmm.split(":")
    return int(hour) * 60 + int(minute)


def covers(start: str, end: str, minute: int) -> bool:
    a, b = minutes(start), minutes(end)
    return a <= minute < b if a < b else minute >= a or minute < b  # si no, cruza la medianoche


def current_shift(db: Session, now: datetime) -> BotShift | None:
    """Turno vigente. `now` con zona horaria (si no la trae, se toma como UTC)."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(bot_zone())
    minute = local.hour * 60 + local.minute
    shifts = db.scalars(select(BotShift).order_by(BotShift.id)).all()
    return next((s for s in shifts if covers(s.start, s.end, minute)), None)
