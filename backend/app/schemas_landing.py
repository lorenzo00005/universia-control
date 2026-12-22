"""Esquemas de las landings: diseño, ajustes generales, Pixel y métricas."""
import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
IMAGE_RE = re.compile(r"^/uploads/[A-Za-z0-9._-]{1,120}$")
SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,58}[a-z0-9])?$")
PIXEL_RE = re.compile(r"^\d{5,20}$")

Align = Literal["left", "center", "right"]


def _clean_lines(value: list[str], max_items: int, max_len: int) -> list[str]:
    lines = [line.strip() for line in value if line and line.strip()]
    return [line[:max_len] for line in lines[:max_items]]


class LandingDesign(BaseModel):
    """Todo lo visual de la página. Los colores y las imágenes se validan: nunca llegan crudos al HTML."""

    kicker: str = Field(default="", max_length=80)
    title: str = Field(default="Escribinos por WhatsApp", max_length=140)
    highlight: str = Field(default="", max_length=60)
    subtitle: str = Field(default="Te respondemos al instante, en una charla directa con una persona.", max_length=400)
    cta_text: str = Field(default="Escribir por WhatsApp", max_length=60)
    cta_note: str = Field(default="", max_length=120)
    trust_text: str = Field(default="", max_length=300)
    benefits: list[str] = Field(default_factory=list)
    badges: list[str] = Field(default_factory=list)
    footer: str = Field(default="", max_length=300)

    align: Align = "center"

    bg_color: str = "#0F172A"
    primary_color: str = "#38BDF8"
    kicker_color: str = ""  # vacío = usa el color principal
    button_color: str = "#25D366"
    button_text_color: str = "#06210F"
    text_color: str = "#F8FAFC"

    logo_url: str = ""
    hero_url: str = ""
    background_url: str = ""
    logo_size: int = Field(default=100, ge=40, le=300)  # porcentaje
    hero_size: int = Field(default=60, ge=10, le=100)  # porcentaje del ancho
    overlay: int = Field(default=35, ge=0, le=90)  # oscuridad sobre la imagen de fondo

    button_anim: Literal["none", "shine", "pulse"] = "shine"
    aurora: bool = False
    stars: bool = False
    float_images: bool = True
    glass_cards: bool = True
    fade_in: bool = True
    force_motion: bool = False  # animar aunque el celular tenga "reducir movimiento"

    ask_name: bool = False
    ask_name_label: str = Field(default="Ingresá tu nombre", max_length=60)

    show_hero: bool = True
    show_benefits: bool = True
    show_trust: bool = False
    show_footer: bool = True

    model_config = ConfigDict(extra="ignore")

    @field_validator("benefits")
    @classmethod
    def _benefits(cls, v: list[str]) -> list[str]:
        return _clean_lines(v, 8, 120)

    @field_validator("badges")
    @classmethod
    def _badges(cls, v: list[str]) -> list[str]:
        return _clean_lines(v, 6, 40)

    @field_validator("bg_color", "primary_color", "button_color", "button_text_color", "text_color")
    @classmethod
    def _hex(cls, v: str) -> str:
        if not HEX_RE.match(v):
            raise ValueError("Color inválido: usá el formato #RRGGBB")
        return v

    @field_validator("kicker_color")
    @classmethod
    def _optional_hex(cls, v: str) -> str:
        if v and not HEX_RE.match(v):
            raise ValueError("Color inválido: usá el formato #RRGGBB")
        return v

    @field_validator("logo_url", "hero_url", "background_url")
    @classmethod
    def _image(cls, v: str) -> str:
        if v and not IMAGE_RE.match(v):
            raise ValueError("La imagen debe ser una subida desde el panel")
        return v


def _check_slug(v: str) -> str:
    v = v.strip().lower()
    if not SLUG_RE.match(v):
        raise ValueError("La ruta usa solo minúsculas, números y guiones (máx. 60)")
    return v


class LandingCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str | None = None

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str | None) -> str | None:
        return _check_slug(v) if v else None


HOST_RE = re.compile(r"^(?=.{4,200}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")


def check_host(v: str) -> str:
    host = v.strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
    if not HOST_RE.match(host):
        raise ValueError("Escribí solo el dominio, por ejemplo promo.tudominio.com")
    return host


class LandingGeneralUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    slug: str | None = None
    status: Literal["active", "paused"] | None = None
    wa_message: str | None = Field(default=None, min_length=1, max_length=500)
    auto_redirect: bool | None = None
    redirect_seconds: int | None = Field(default=None, ge=1, le=60)
    all_numbers: bool | None = None
    number_ids: list[int] | None = None
    domain: str | None = None  # "" = quitar el link propio

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str | None) -> str | None:
        return _check_slug(v) if v is not None else None

    @field_validator("domain")
    @classmethod
    def _domain(cls, v: str | None) -> str | None:
        return check_host(v) if v else v


class LandingMetaUpdate(BaseModel):
    meta_pixel_id: str | None = None
    meta_access_token: str | None = Field(default=None, max_length=500)  # None o "" = no cambiar
    clear_meta_token: bool = False
    meta_test_event_code: str | None = Field(default=None, max_length=60)

    @field_validator("meta_pixel_id")
    @classmethod
    def _pixel(cls, v: str | None) -> str | None:
        v = (v or "").strip()
        if v and not PIXEL_RE.match(v):
            raise ValueError("El Pixel ID son solo números")
        return v


class LandingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str
    status: str
    domain: str | None = None
    public_url: str = ""  # link que se comparte; "/l/<ruta>" si todavía no hay dominio configurado
    # Link automático: online | needs_login | needs_approval | starting | agent_offline (None = no aplica)
    link_state: str | None = None
    link_auth_url: str | None = None  # para aprobar el nodo en Tailscale
    wa_message: str
    auto_redirect: bool
    redirect_seconds: int
    all_numbers: bool
    number_ids: list[int] = []
    meta_pixel_id: str | None
    has_meta_token: bool = False
    meta_token_hint: str | None = None  # últimos 4 caracteres
    meta_test_event_code: str | None
    design: LandingDesign
    views: int = 0
    clicks: int = 0
    created_at: datetime
    updated_at: datetime


class PreviewIn(BaseModel):
    """Borrador sin guardar: el editor lo manda para ver la página mientras se edita."""

    design: LandingDesign
    auto_redirect: bool = False
    redirect_seconds: int = Field(default=5, ge=1, le=60)


class ImageOut(BaseModel):
    url: str


class VisitIn(BaseModel):
    fbclid: str | None = Field(default=None, max_length=500)
    fbc: str | None = Field(default=None, max_length=500)
    fbp: str | None = Field(default=None, max_length=200)
    source_url: str | None = Field(default=None, max_length=1000)
    utm_source: str | None = Field(default=None, max_length=160)
    utm_medium: str | None = Field(default=None, max_length=160)
    utm_campaign: str | None = Field(default=None, max_length=160)
    utm_content: str | None = Field(default=None, max_length=160)


class GoIn(BaseModel):
    code: str | None = Field(default=None, max_length=12)
    name: str | None = Field(default=None, max_length=60)


class GoOut(BaseModel):
    url: str


class LandingStats(BaseModel):
    days: int
    views: int
    clicks: int
    chats: int
    sales: int
    click_rate: float | None  # clics / visitas
    chat_rate: float | None  # chats / clics
