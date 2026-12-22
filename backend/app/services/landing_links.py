"""Links propios automáticos: un nodo de Tailscale Funnel por landing, sin correr scripts a mano.

El servicio `landing-links` (docker-compose.usb.yml) pide acá la lista de landings, levanta un nodo
por cada una (https://<ruta>.<tu-red>.ts.net) y devuelve el estado de cada nodo. El panel muestra ese
estado y, si falta, el link para aprobar el nodo en Tailscale. Se activa con LANDING_LINKS_SECRET.
"""
import re
import time
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Landing

SLUG_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,58}[a-z0-9])?$")
HOST_RE = re.compile(r"^(?=.{4,200}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
AUTH_URL_RE = re.compile(r"^https://login\.tailscale\.com/[A-Za-z0-9/_?=&.-]{1,200}$")
STATES = {"online", "needs_login", "needs_approval", "needs_https", "starting"}
AGENT_TIMEOUT = 90  # segundos sin noticias del servicio de links -> se considera apagado


@dataclass
class LinkStatus:
    state: str
    auth_url: str | None = None


_status: dict[str, LinkStatus] = {}
_last_report: float | None = None


def enabled() -> bool:
    return bool(get_settings().landing_links_secret)


def reset() -> None:
    global _last_report
    _status.clear()
    _last_report = None


def wanted(db: Session) -> list[str]:
    """Landings que llevan link automático: todas menos las que tienen un dominio propio cargado."""
    return [s for s in db.scalars(select(Landing.slug).where(Landing.domain.is_(None)).order_by(Landing.id)) if SLUG_RE.match(s)]


def apply_report(db: Session, text: str) -> int:
    """Procesa el informe del servicio: una línea por landing, "<ruta> <estado> <dominio|-> <link|->"."""
    global _last_report
    reported: dict[str, tuple[str, str | None, str | None]] = {}
    for line in text.splitlines()[:500]:
        parts = line.split()
        if len(parts) != 4 or not SLUG_RE.match(parts[0]) or parts[1] not in STATES:
            continue
        host = parts[2].rstrip(".").lower()
        auth = parts[3]
        reported[parts[0]] = (
            parts[1],
            host if HOST_RE.match(host) else None,
            auth if AUTH_URL_RE.match(auth) else None,
        )
    _status.clear()
    for slug, (state, _host, auth) in reported.items():
        _status[slug] = LinkStatus(state=state, auth_url=auth if state == "needs_login" else None)
    _last_report = time.monotonic()

    changed = 0
    for landing in db.scalars(select(Landing).where(Landing.slug.in_(list(reported)) | Landing.link_host.is_not(None))):
        state, host, _auth = reported.get(landing.slug, ("gone", None, None))
        if state == "online" and host:
            new = host
        elif state == "starting":
            new = landing.link_host  # reiniciando: se mantiene el link que ya andaba
        else:
            new = None  # sin aprobar, quitado, o la landing ya usa un dominio propio
        if landing.domain:
            new = None
        if new != landing.link_host:
            landing.link_host = new
            changed += 1
    if changed:
        db.commit()
    return len(reported)


def status_for(landing: Landing) -> LinkStatus | None:
    """Estado del link automático de esta landing (None: la función está apagada o usa dominio propio)."""
    if not enabled() or landing.domain:
        return None
    if _last_report is None or time.monotonic() - _last_report > AGENT_TIMEOUT:
        return LinkStatus(state="agent_offline")
    return _status.get(landing.slug) or LinkStatus(state="starting")
