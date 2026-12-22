"""Cada landing puede tener su propio link (dominio), además de /l/<ruta> en el host compartido.

Orden: dominio propio de la landing -> link automático (landing-links) -> <ruta>.<dominio base> -> <LANDING_PUBLIC_URL>/l/<ruta>.
"""
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Landing


def request_host(request: Request) -> str:
    return (request.headers.get("host") or "").split(":")[0].strip().lower()


def base_domain() -> str:
    return get_settings().landing_base_domain.strip().strip(".").lower()


def landing_for_host(db: Session, host: str) -> Landing | None:
    """La landing a la que pertenece este host, o None si es un host compartido (panel, universia…)."""
    if not host:
        return None
    landing = db.scalar(select(Landing).where(Landing.domain == host))
    if landing:
        return landing
    landing = db.scalar(select(Landing).where(Landing.link_host == host, Landing.domain.is_(None)))
    if landing:
        return landing
    base = base_domain()
    if base and host.endswith("." + base):
        sub = host[: -(len(base) + 1)]
        if "." not in sub:
            return db.scalar(select(Landing).where(Landing.slug == sub))
    return None


def public_url(landing: Landing) -> str:
    if landing.domain:
        return f"https://{landing.domain}"
    if landing.link_host:
        return f"https://{landing.link_host}"
    base = base_domain()
    if base:
        return f"https://{landing.slug}.{base}"
    shared = get_settings().landing_public_url.rstrip("/")
    return f"{shared}/l/{landing.slug}" if shared else f"/l/{landing.slug}"
