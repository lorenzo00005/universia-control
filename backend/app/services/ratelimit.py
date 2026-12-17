"""Límite simple por IP para los endpoints públicos de las landings (en memoria, por proceso)."""
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status

WINDOW_SECONDS = 60
MAX_HITS = 60

_hits: dict[str, deque[float]] = defaultdict(deque)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip() or "unknown"
    return request.client.host if request.client else "unknown"


def check(request: Request, bucket: str) -> None:
    key = f"{bucket}:{client_ip(request)}"
    now = time.monotonic()
    queue = _hits[key]
    while queue and now - queue[0] > WINDOW_SECONDS:
        queue.popleft()
    if len(queue) >= MAX_HITS:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Demasiados intentos, esperá un momento")
    queue.append(now)


# ---- Login: se cuentan solo los intentos fallidos ----
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_PER_ACCOUNT = 5   # fallos seguidos por (IP, email)
LOGIN_MAX_PER_IP = 30       # fallos de una misma IP contra cualquier email
_MAX_TRACKED = 5000

_fails: dict[str, deque[float]] = defaultdict(deque)


def _recent(key: str, now: float) -> deque[float]:
    queue = _fails[key]
    while queue and now - queue[0] > LOGIN_WINDOW_SECONDS:
        queue.popleft()
    return queue


def _account_key(request: Request, email: str) -> str:
    return f"acc:{client_ip(request)}:{email.strip().lower()[:200]}"


def login_check(request: Request, email: str) -> None:
    """Corta con 429 si esta IP (o esta IP con este email) ya falló demasiadas veces."""
    now = time.monotonic()
    ip_fails = _recent(f"ip:{client_ip(request)}", now)
    acc_fails = _recent(_account_key(request, email), now)
    blocked = len(ip_fails) >= LOGIN_MAX_PER_IP or len(acc_fails) >= LOGIN_MAX_PER_ACCOUNT
    if blocked:
        oldest = (ip_fails if len(ip_fails) >= LOGIN_MAX_PER_IP else acc_fails)[0]
        wait = max(1, int(LOGIN_WINDOW_SECONDS - (now - oldest)))
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Demasiados intentos fallidos. Esperá unos minutos y probá de nuevo.",
            headers={"Retry-After": str(wait)},
        )


def login_failed(request: Request, email: str) -> None:
    if len(_fails) > _MAX_TRACKED:  # evita que mandar emails al azar llene la memoria
        now = time.monotonic()
        for key in [k for k in _fails if not _recent(k, now)]:
            del _fails[key]
        if len(_fails) > _MAX_TRACKED:
            _fails.clear()
    now = time.monotonic()
    _recent(f"ip:{client_ip(request)}", now).append(now)
    _recent(_account_key(request, email), now).append(now)


def login_succeeded(request: Request, email: str) -> None:
    _fails.pop(_account_key(request, email), None)


def reset() -> None:
    _hits.clear()
    _fails.clear()
