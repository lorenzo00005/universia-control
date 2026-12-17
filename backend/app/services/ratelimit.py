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


def reset() -> None:
    _hits.clear()
