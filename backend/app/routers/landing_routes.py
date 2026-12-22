"""Administración de landings (solo admin): crear, editar diseño, Pixel, imágenes y métricas."""
import re
import unicodedata
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import require_admin
from app.models import (
    ClickTrack, ConversationAttribution, Conversation, ConversionEvent, Landing, LandingEvent,
    LandingNumber, User, WhatsAppNumber, utcnow,
)
from app.schemas_landing import (
    ImageOut, LandingCreate, LandingDesign, LandingGeneralUpdate, LandingMetaUpdate, LandingOut,
    LandingStats, PreviewIn,
)
from app.services import landing_files, landing_links
from app.services.landing_hosts import base_domain, public_url
from app.services.landing_render import render_landing

router = APIRouter(prefix="/landings", tags=["landings"], dependencies=[Depends(require_admin)])

HTML_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def slugify(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:60].strip("-")
    return slug or "landing"


def unique_slug(db: Session, base: str, *, ignore_id: int | None = None) -> str:
    candidate, n = base, 1
    while True:
        taken = db.scalar(select(Landing.id).where(Landing.slug == candidate))
        if taken is None or taken == ignore_id:
            return candidate
        n += 1
        suffix = f"-{n}"
        candidate = base[: 60 - len(suffix)].rstrip("-") + suffix


def get_landing(db: Session, landing_id: int) -> Landing:
    landing = db.get(Landing, landing_id)
    if landing is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Landing no encontrada")
    return landing


def _counts(db: Session, ids: list[int]) -> dict[tuple[int, str], int]:
    if not ids:
        return {}
    rows = db.execute(
        select(LandingEvent.landing_id, LandingEvent.kind, func.count(LandingEvent.id))
        .where(LandingEvent.landing_id.in_(ids))
        .group_by(LandingEvent.landing_id, LandingEvent.kind)
    ).all()
    return {(landing_id, kind): n for landing_id, kind, n in rows}


def to_out(db: Session, landings: list[Landing]) -> list[LandingOut]:
    ids = [landing.id for landing in landings]
    counts = _counts(db, ids)
    numbers: dict[int, list[int]] = {i: [] for i in ids}
    if ids:
        for landing_id, number_id in db.execute(
            select(LandingNumber.landing_id, LandingNumber.number_id).where(LandingNumber.landing_id.in_(ids))
        ):
            numbers[landing_id].append(number_id)
    out = []
    for landing in landings:
        token = landing.meta_access_token or ""
        link = landing_links.status_for(landing)
        out.append(
            LandingOut(
                id=landing.id, name=landing.name, slug=landing.slug, status=landing.status,
                domain=landing.domain, public_url=public_url(landing),
                link_state=link.state if link else None, link_auth_url=link.auth_url if link else None,
                wa_message=landing.wa_message, auto_redirect=landing.auto_redirect,
                redirect_seconds=landing.redirect_seconds, all_numbers=landing.all_numbers,
                number_ids=sorted(numbers[landing.id]), meta_pixel_id=landing.meta_pixel_id,
                has_meta_token=bool(token), meta_token_hint=token[-4:] if token else None,
                meta_test_event_code=landing.meta_test_event_code,
                design=LandingDesign.model_validate(landing.design or {}),
                views=counts.get((landing.id, "view"), 0), clicks=counts.get((landing.id, "click"), 0),
                created_at=landing.created_at, updated_at=landing.updated_at,
            )
        )
    return out


def effective_pixel(landing: Landing) -> str | None:
    return landing.meta_pixel_id or get_settings().meta_pixel_id or None


@router.get("", response_model=list[LandingOut])
def list_landings(db: Session = Depends(get_db)):
    return to_out(db, list(db.scalars(select(Landing).order_by(Landing.created_at, Landing.id))))


@router.post("", response_model=LandingOut, status_code=status.HTTP_201_CREATED)
def create_landing(data: LandingCreate, db: Session = Depends(get_db)):
    if data.slug and db.scalar(select(Landing.id).where(Landing.slug == data.slug)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya existe una landing con esa ruta")
    slug = data.slug or unique_slug(db, slugify(data.name))
    landing = Landing(name=data.name.strip(), slug=slug, design=LandingDesign().model_dump())
    db.add(landing)
    db.commit()
    return to_out(db, [landing])[0]


@router.post("/preview", response_class=Response)
def preview_draft(data: PreviewIn):
    """Vista previa del borrador del editor: no guarda nada ni carga el Pixel ni registra visitas."""
    page = render_landing(
        slug="preview", design=data.design, auto_redirect=data.auto_redirect,
        redirect_seconds=data.redirect_seconds, preview=True,
    )
    return Response(page, media_type="text/html; charset=utf-8", headers=HTML_HEADERS)


@router.get("/{landing_id}", response_model=LandingOut)
def read_landing(landing_id: int, db: Session = Depends(get_db)):
    return to_out(db, [get_landing(db, landing_id)])[0]


@router.get("/{landing_id}/preview", response_class=Response)
def preview_saved(landing_id: int, db: Session = Depends(get_db)):
    landing = get_landing(db, landing_id)
    page = render_landing(
        slug=landing.slug, design=LandingDesign.model_validate(landing.design or {}),
        auto_redirect=landing.auto_redirect, redirect_seconds=landing.redirect_seconds, preview=True,
    )
    return Response(page, media_type="text/html; charset=utf-8", headers=HTML_HEADERS)


@router.patch("/{landing_id}", response_model=LandingOut)
def update_general(landing_id: int, data: LandingGeneralUpdate, db: Session = Depends(get_db)):
    landing = get_landing(db, landing_id)
    changes = data.model_dump(exclude_unset=True, exclude={"number_ids", "domain"})
    if "domain" in data.model_fields_set:
        domain = data.domain or None
        base = base_domain()
        if domain and base and (domain == base or domain.endswith("." + base)):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Ese dominio ya lo usa el link automático; usá otro")
        if domain and db.scalar(select(Landing.id).where(
            (Landing.domain == domain) | (Landing.link_host == domain), Landing.id != landing.id
        )):
            raise HTTPException(status.HTTP_409_CONFLICT, "Otra landing ya usa ese dominio")
        landing.domain = domain
        if domain:
            landing.link_host = None  # el dominio propio reemplaza al link automático
    if "slug" in changes and changes["slug"] != landing.slug:
        if db.scalar(select(Landing.id).where(Landing.slug == changes["slug"])):
            raise HTTPException(status.HTTP_409_CONFLICT, "Ya existe una landing con esa ruta")
        landing.link_host = None  # el link automático sale de la ruta: se arma uno nuevo
    for field, value in changes.items():
        if value is None:
            continue
        setattr(landing, field, value.strip() if isinstance(value, str) else value)
    if data.number_ids is not None:
        valid = set(db.scalars(select(WhatsAppNumber.id).where(WhatsAppNumber.id.in_(data.number_ids))))
        db.execute(delete(LandingNumber).where(LandingNumber.landing_id == landing.id))
        for number_id in sorted(valid):
            db.add(LandingNumber(landing_id=landing.id, number_id=number_id))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya existe una landing con esa ruta") from exc
    return to_out(db, [landing])[0]


@router.put("/{landing_id}/design", response_model=LandingOut)
def update_design(landing_id: int, design: LandingDesign, db: Session = Depends(get_db)):
    landing = get_landing(db, landing_id)
    landing.design = design.model_dump()
    db.commit()
    landing_files.cleanup(db, landing.id)
    return to_out(db, [landing])[0]


@router.patch("/{landing_id}/meta", response_model=LandingOut)
def update_meta(landing_id: int, data: LandingMetaUpdate, db: Session = Depends(get_db)):
    landing = get_landing(db, landing_id)
    if "meta_pixel_id" in data.model_fields_set:
        landing.meta_pixel_id = data.meta_pixel_id or None
    if "meta_test_event_code" in data.model_fields_set:
        landing.meta_test_event_code = (data.meta_test_event_code or "").strip() or None
    if data.clear_meta_token:
        landing.meta_access_token = None
    elif data.meta_access_token and data.meta_access_token.strip():
        landing.meta_access_token = data.meta_access_token.strip()
    db.commit()
    return to_out(db, [landing])[0]


@router.post("/{landing_id}/duplicate", response_model=LandingOut, status_code=status.HTTP_201_CREATED)
def duplicate_landing(landing_id: int, db: Session = Depends(get_db)):
    src = get_landing(db, landing_id)
    copy = Landing(
        name=f"{src.name} (copia)"[:120], slug=unique_slug(db, f"{src.slug}-copia"[:60]), status="paused",
        wa_message=src.wa_message, auto_redirect=src.auto_redirect, redirect_seconds=src.redirect_seconds,
        all_numbers=src.all_numbers, design=dict(src.design or {}),
        meta_pixel_id=src.meta_pixel_id, meta_test_event_code=src.meta_test_event_code,
        # el token no se copia: es una credencial propia de cada landing
    )
    db.add(copy)
    db.flush()
    for number_id in db.scalars(select(LandingNumber.number_id).where(LandingNumber.landing_id == src.id)):
        db.add(LandingNumber(landing_id=copy.id, number_id=number_id))
    db.commit()
    return to_out(db, [copy])[0]


@router.delete("/{landing_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_landing(landing_id: int, db: Session = Depends(get_db)):
    landing = get_landing(db, landing_id)
    # Los clics ya guardados conservan la atribución a la campaña, solo pierden el vínculo con la página
    for click in db.scalars(select(ClickTrack).where(ClickTrack.landing_id == landing.id)):
        click.landing_id = None
    db.execute(delete(LandingEvent).where(LandingEvent.landing_id == landing.id))
    db.execute(delete(LandingNumber).where(LandingNumber.landing_id == landing.id))
    db.delete(landing)
    db.commit()
    landing_files.cleanup(db, landing_id)


@router.post("/{landing_id}/images", response_model=ImageOut, status_code=status.HTTP_201_CREATED)
async def upload_image(
    landing_id: int,
    file: UploadFile,
    kind: Literal["logo", "hero", "background"] = Query(...),
    db: Session = Depends(get_db),
):
    get_landing(db, landing_id)
    data = await file.read(landing_files.MAX_IMAGE_BYTES + 1)
    if len(data) > landing_files.MAX_IMAGE_BYTES:
        raise HTTPException(413, "La imagen pesa más de 5 MB")
    url = landing_files.save_image(landing_id, kind, data)
    if url is None:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Subí una imagen PNG, JPG, WEBP o GIF")
    return ImageOut(url=url)


@router.get("/{landing_id}/stats", response_model=LandingStats)
def landing_stats(landing_id: int, days: int = Query(15, ge=1, le=365), db: Session = Depends(get_db)):
    landing = get_landing(db, landing_id)
    since = utcnow() - timedelta(days=days)

    def count(kind: str) -> int:
        return db.scalar(
            select(func.count(LandingEvent.id)).where(
                LandingEvent.landing_id == landing.id, LandingEvent.kind == kind, LandingEvent.created_at >= since
            )
        ) or 0

    views, clicks = count("view"), count("click")
    chats = db.scalar(
        select(func.count(ConversationAttribution.id))
        .join(ClickTrack, ClickTrack.id == ConversationAttribution.click_id)
        .where(ClickTrack.landing_id == landing.id, ConversationAttribution.created_at >= since)
    ) or 0
    sales = db.scalar(
        select(func.count(func.distinct(ConversionEvent.conversation_id)))
        .join(Conversation, Conversation.id == ConversionEvent.conversation_id)
        .join(ConversationAttribution, ConversationAttribution.conversation_id == Conversation.id)
        .join(ClickTrack, ClickTrack.id == ConversationAttribution.click_id)
        .where(ClickTrack.landing_id == landing.id, ConversionEvent.event_name == "Purchase",
               ConversionEvent.created_at >= since)
    ) or 0
    return LandingStats(
        days=days, views=views, clicks=clicks, chats=chats, sales=sales,
        click_rate=round(clicks / views, 4) if views else None,
        chat_rate=round(chats / clicks, 4) if clicks else None,
    )
