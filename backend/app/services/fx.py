"""Cotización del dólar blue (precio de venta) para mandar las ventas en pesos a Meta en USD."""
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

import httpx

from app.config import get_settings

BLUE_URL = "https://dolarapi.com/v1/dolares/blue"


class FxUnavailable(Exception):
    """No hay cotización: ni la API, ni caché, ni USD_BLUE_FALLBACK_RATE."""


@dataclass(frozen=True)
class Quote:
    rate: float
    source: str  # dolarapi (fresca) | cache (API caída, última conocida) | fallback (.env)
    updated_at: datetime | None


@dataclass(frozen=True)
class Conversion:
    value: float | None
    currency: str
    original_value: float | None = None
    original_currency: str | None = None
    fx_rate: float | None = None


_lock = threading.Lock()
_cached: Quote | None = None
_fetched_at = 0.0
_clock = time.monotonic  # reemplazable en tests


def _new_client() -> httpx.Client:  # reemplazable en tests
    return httpx.Client(timeout=5)


def reset_cache() -> None:
    global _cached, _fetched_at
    with _lock:
        _cached, _fetched_at = None, 0.0


def _fetch() -> Quote:
    with _new_client() as client:
        r = client.get(BLUE_URL)
        r.raise_for_status()
        data = r.json()
    rate = float(data["venta"])
    if rate <= 0:
        raise ValueError(f"cotización inválida: {rate}")
    try:
        updated = datetime.fromisoformat(str(data["fechaActualizacion"]).replace("Z", "+00:00"))
    except (KeyError, ValueError):
        updated = datetime.now(timezone.utc)
    return Quote(rate=rate, source="dolarapi", updated_at=updated)


def get_usd_blue() -> Quote:
    """Cotización con caché en memoria; si la API falla usa la última conocida o el respaldo del .env."""
    global _cached, _fetched_at
    settings = get_settings()
    now = _clock()
    with _lock:
        if _cached is not None and now - _fetched_at < settings.usd_rate_cache_minutes * 60:
            return _cached
    try:
        quote = _fetch()
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        with _lock:
            if _cached is not None:
                return Quote(rate=_cached.rate, source="cache", updated_at=_cached.updated_at)
        if settings.usd_blue_fallback_rate:
            return Quote(rate=settings.usd_blue_fallback_rate, source="fallback", updated_at=None)
        raise FxUnavailable(
            f"No se pudo obtener la cotización del dólar blue ({type(exc).__name__}: {exc}) "
            "y no hay USD_BLUE_FALLBACK_RATE en el .env. El evento no se envió a Meta."
        ) from exc
    with _lock:
        _cached, _fetched_at = quote, now
    return quote


def ars_to_usd(value: float, rate: float) -> float:
    """Divide por la cotización y redondea a 2 decimales (mitad hacia arriba, sin errores de float)."""
    result = Decimal(str(value)) / Decimal(str(rate))
    return float(result.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def convert_sale(value: float | None, currency: str | None) -> Conversion:
    """Monto cargado por el operador -> lo que se manda a Meta. Lanza FxUnavailable si falta cotización."""
    settings = get_settings()
    currency = (currency or settings.meta_default_currency).upper()
    if not settings.meta_convert_to_usd or currency != "ARS":
        return Conversion(value=value, currency=currency)
    if value is None:  # venta sin monto: Meta no recibe value, no hace falta cotizar
        return Conversion(value=None, currency="USD", original_currency=currency)
    quote = get_usd_blue()
    return Conversion(
        value=ars_to_usd(value, quote.rate),
        currency="USD",
        original_value=value,
        original_currency=currency,
        fx_rate=quote.rate,
    )
