"""Lo que ve el público: la página /l/<ruta>, el registro de visitas y el link de WhatsApp."""
import re
import time
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import ClickTrack, Landing, LandingEvent, LandingNumber, WhatsAppNumber
from app.routers.landing_routes import effective_pixel
from app.schemas import ClickOut
from app.schemas_landing import GoIn, GoOut, LandingDesign, VisitIn
from app.services import ratelimit
from app.services.attribution import build_fbc, new_code
from app.services.landing_render import render_landing, unavailable_page
from app.services.ratelimit import client_ip

router = APIRouter(prefix="/l", tags=["landing-public"])

PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}


def active_landing(db: Session, slug: str) -> Landing:
    landing = db.scalar(select(Landing).where(Landing.slug == slug))
    if landing is None or landing.status != "active":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Landing no disponible")
    return landing


def build_message(template: str, code: str | None, name: str | None) -> str:
    """Arma el texto de WhatsApp. {ref} pasa a [CÓDIGO] (así lo lee la atribución); {nombre} es opcional."""
    tag = f"[{code}]" if code else ""
    text = template.replace("{ref}", tag) if "{ref}" in template else f"{template} {tag}"
    clean_name = (name or "").strip()
    if "{nombre}" in text:
        text = text.replace("{nombre}", clean_name)
    elif clean_name:
        text = f"{text} Mi nombre es {clean_name}."
    return re.sub(r"[ \t]+", " ", text).strip()


def pick_number(db: Session, landing: Landing) -> WhatsAppNumber | None:
    """Reparte los clics: entre los números habilitados y conectados, el que menos recibió."""
    query = select(WhatsAppNumber).where(WhatsAppNumber.status == "WORKING", WhatsAppNumber.phone.is_not(None))
    if not landing.all_numbers:
        query = query.where(
            WhatsAppNumber.id.in_(select(LandingNumber.number_id).where(LandingNumber.landing_id == landing.id))
        )
    candidates = [n for n in db.scalars(query) if re.sub(r"\D", "", n.phone or "")]
    if not candidates:
        return None
    received = dict(
        db.execute(
            select(LandingEvent.number_id, func.count(LandingEvent.id))
            .where(LandingEvent.landing_id == landing.id, LandingEvent.kind == "click",
                   LandingEvent.number_id.in_([n.id for n in candidates]))
            .group_by(LandingEvent.number_id)
        ).all()
    )
    return min(candidates, key=lambda n: (received.get(n.id, 0), n.id))


@router.get("/{slug}", response_class=Response)
def landing_page(slug: str, db: Session = Depends(get_db)):
    landing = db.scalar(select(Landing).where(Landing.slug == slug))
    if landing is None or landing.status != "active":
        return Response(unavailable_page(), status_code=404, media_type="text/html; charset=utf-8", headers=PAGE_HEADERS)
    page = render_landing(
        slug=landing.slug, design=LandingDesign.model_validate(landing.design or {}),
        pixel_id=effective_pixel(landing), auto_redirect=landing.auto_redirect,
        redirect_seconds=landing.redirect_seconds,
    )
    return Response(page, media_type="text/html; charset=utf-8", headers=PAGE_HEADERS)


@router.post("/{slug}/visit", response_model=ClickOut, status_code=status.HTTP_201_CREATED)
def visit(slug: str, data: VisitIn, request: Request, db: Session = Depends(get_db)):
    ratelimit.check(request, "visit")
    landing = active_landing(db, slug)
    click = ClickTrack(
        code=new_code(db), landing_id=landing.id, fbclid=data.fbclid,
        fbc=build_fbc(data.fbc, data.fbclid, int(time.time() * 1000)), fbp=data.fbp,
        client_ip=client_ip(request), user_agent=(request.headers.get("user-agent") or "")[:500] or None,
        source_url=data.source_url, utm_source=data.utm_source, utm_medium=data.utm_medium,
        utm_campaign=data.utm_campaign, utm_content=data.utm_content,
    )
    db.add(click)
    db.add(LandingEvent(landing_id=landing.id, kind="view"))
    db.commit()
    return ClickOut(code=click.code)


@router.post("/{slug}/go", response_model=GoOut)
def go_to_whatsapp(slug: str, data: GoIn, request: Request, db: Session = Depends(get_db)):
    ratelimit.check(request, "go")
    landing = active_landing(db, slug)
    code = None
    if data.code:
        code = db.scalar(
            select(ClickTrack.code).where(ClickTrack.code == data.code.upper(), ClickTrack.landing_id == landing.id)
        )
    number = pick_number(db, landing)
    if number is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Por ahora no hay líneas disponibles. Probá de nuevo en unos minutos.")
    db.add(LandingEvent(landing_id=landing.id, kind="click", number_id=number.id))
    db.commit()
    text = build_message(landing.wa_message, code, data.name)
    digits = re.sub(r"\D", "", number.phone or "")
    return GoOut(url=f"https://wa.me/{digits}?text={quote(text)}")
