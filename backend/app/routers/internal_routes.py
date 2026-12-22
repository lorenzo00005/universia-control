"""Endpoints que usa el servicio landing-links (red interna de Docker; el nginx no los publica)."""
import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.services import landing_links

router = APIRouter(prefix="/internal/landing-links", tags=["internal"], include_in_schema=False)


def check_agent(x_agent_secret: str = Header(default="")) -> None:
    secret = get_settings().landing_links_secret
    if not secret:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if not hmac.compare_digest(x_agent_secret.encode(), secret.encode()):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Secreto inválido")


@router.get("", dependencies=[Depends(check_agent)])
def list_links(db: Session = Depends(get_db)) -> Response:
    # "ok" primero: el servicio distingue "no hay landings" de una respuesta rota y no borra nodos por error
    body = "ok\n" + "".join(f"{slug}\n" for slug in landing_links.wanted(db))
    return Response(body, media_type="text/plain")


@router.post("/status", dependencies=[Depends(check_agent)])
async def report_status(request: Request, db: Session = Depends(get_db)) -> dict:
    raw = await request.body()
    if len(raw) > 64 * 1024:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
    return {"ok": True, "links": landing_links.apply_report(db, raw.decode("utf-8", "replace"))}
