from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./dev.db"
    waha_url: str = "http://waha:3000"
    waha_api_key: str = ""
    # Dirección (vista desde el navegador) del dashboard de WAHA, para la pestaña "WAHA" del panel
    waha_public_url: str = "http://localhost:3001"
    backend_internal_url: str = "http://backend:8000"
    webhook_secret: str = "change-me"
    jwt_secret: str = "change-me"
    jwt_expire_minutes: int = 60 * 12
    admin_email: str = "admin@example.com"
    admin_password: str = "change-me"
    cors_origins: str = "http://localhost:5173"
    # Carpeta donde se guardan las imágenes que se suben a las landings (en Docker: un volumen)
    upload_dir: str = "uploads"
    # Imágenes y archivos de los chats de WhatsApp (privados: solo se sirven con sesión iniciada)
    media_dir: str = "media"
    media_max_mb: int = 25
    # Bot de atención. Sin proveedor de IA funciona solo con reglas.
    bot_ai_provider: str = ""  # none | anthropic | deepseek; vacío: el que tenga clave (primero anthropic)
    anthropic_api_key: str = ""
    deepseek_api_key: str = ""
    deepseek_model: str = ""  # vacío: DEEPSEEK_MODEL de services/bot_ai_client.py
    deepseek_base_url: str = ""  # vacío: DEEPSEEK_URL de services/bot_ai_client.py
    bot_learning_use_ai: bool = True  # el modo aprendizaje también consulta a la IA
    bot_model: str = "claude-haiku-5-5"  # modelo de Anthropic
    bot_timezone: str = "America/Argentina/Buenos_Aires"
    bot_max_concurrent: int = 3  # chats en los que "escribe" a la vez
    bot_burst_wait: int = 10  # segundos sin mensajes nuevos antes de analizar (se puede cambiar en el panel)
    bot_worker_enabled: bool = True  # los tests lo apagan
    # Dirección pública del CRM para armar los links de las landings (vacío: la del navegador)
    landing_public_url: str = ""
    # Dominio base: cada landing queda en https://<ruta>.<dominio base> (DNS comodín *.<dominio base>)
    landing_base_domain: str = ""
    # Links automáticos por landing (servicio landing-links, modo USB). Vacío = apagado.
    landing_links_secret: str = ""
    # Dominios de las landings que llaman a /track/click (separados por coma)
    landing_origins: str = ""
    # Meta Conversions API (Pixel). Sin estos datos los eventos quedan en "not_configured".
    meta_pixel_id: str = ""
    meta_access_token: str = ""
    meta_api_version: str = "v21.0"
    meta_test_event_code: str = ""  # para probar en "Probar eventos" del Administrador de eventos
    meta_default_currency: str = "ARS"  # moneda en la que el operador carga el monto
    # Convierte las ventas en pesos a USD (dólar blue, venta) antes de mandarlas a Meta.
    meta_convert_to_usd: bool = True
    # Cotización de respaldo si la API del dólar falla y no hay ninguna en caché. Sin valor: no se envía.
    usd_blue_fallback_rate: float | None = None
    usd_rate_cache_minutes: int = 30

    @field_validator("bot_learning_use_ai", mode="before")
    @classmethod
    def _empty_is_true(cls, v):
        return True if isinstance(v, str) and not v.strip() else v

    @field_validator("usd_blue_fallback_rate", mode="before")
    @classmethod
    def _empty_is_none(cls, v):
        return None if isinstance(v, str) and not v.strip() else v


@lru_cache
def get_settings() -> Settings:
    return Settings()
