import os
import tempfile

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["WEBHOOK_SECRET"] = "hook-secret"
os.environ["JWT_SECRET"] = "test-jwt-secret-test-jwt-secret-1234"
os.environ["ADMIN_EMAIL"] = "admin@test.com"
os.environ["ADMIN_PASSWORD"] = "admin-pass"
# Los tests de antes asumen montos en ARS; los de conversión la activan explícitamente (test_fx.py)
os.environ["META_CONVERT_TO_USD"] = "false"
os.environ.pop("USD_BLUE_FALLBACK_RATE", None)
os.environ["UPLOAD_DIR"] = tempfile.mkdtemp(prefix="uc-uploads-")
os.environ["MEDIA_DIR"] = tempfile.mkdtemp(prefix="uc-media-")

os.environ["BOT_WORKER_ENABLED"] = "false"  # los tests lo corren a mano, con reloj y espera falsos
for name in ("BOT_AI_PROVIDER", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "DEEPSEEK_MODEL", "DEEPSEEK_BASE_URL", "BOT_LEARNING_USE_AI"):
    os.environ[name] = ""  # ninguna clave real entra en los tests

import pytest
from fastapi.testclient import TestClient

from app.db import Base, engine
from app.main import app
from app.services.providers import SessionInfo


class FakeProvider:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.created: list[str] = []
        self.files: dict[str, bytes] = {}  # ruta /api/files/... -> contenido
        self.media: dict[str, dict] = {}  # id de mensaje -> media que devuelve "volver a bajar"

    def create_session(self, session_name): self.created.append(session_name)
    def list_sessions(self):
        return [SessionInfo(name="sesion1", status="WORKING", phone="5491100000000")]

    def get_session(self, session_name): return SessionInfo(status="WORKING", phone="5491100000000")
    def get_qr(self, session_name): return b"\x89PNG-fake"
    def restart_session(self, session_name): pass
    def delete_session(self, session_name): pass

    def send_text(self, session_name, chat_id, text):
        self.sent.append((session_name, chat_id, text))
        return f"true_{chat_id}_OUT{len(self.sent)}"

    def message_media(self, session_name, chat_id, message_id):
        return self.media.get(message_id)

    def download_file(self, url, max_bytes):
        from urllib.parse import urlsplit

        from app.services.providers import ProviderError

        data = self.files.get(urlsplit(url).path)
        if data is None:
            raise ProviderError("WAHA 404 al bajar el archivo")
        return data


@pytest.fixture(autouse=True)
def no_real_fx_calls(monkeypatch):
    """Ningún test sale a internet a buscar la cotización: si no se mockea, falla."""
    from app.services import fx

    def blocked():
        raise AssertionError("llamada HTTP real a la API del dólar en un test")

    fx.reset_cache()
    monkeypatch.setattr(fx, "_new_client", blocked)
    yield
    fx.reset_cache()


@pytest.fixture(autouse=True)
def no_real_ai_calls(monkeypatch):
    """Ningún test llama a un proveedor de IA de verdad, y cada uno arranca sin pausas por error."""
    from app.services import bot_ai_client

    def blocked(*_):
        raise AssertionError("llamada real a la IA en un test")

    bot_ai_client.breaker.reset()
    monkeypatch.setattr(bot_ai_client, "_http_client", blocked)
    monkeypatch.setattr(bot_ai_client, "_anthropic", blocked)
    yield
    bot_ai_client.breaker.reset()


@pytest.fixture()
def fake_provider(monkeypatch):
    provider = FakeProvider()
    monkeypatch.setattr("app.routers.number_routes.get_provider", lambda number: provider)
    monkeypatch.setattr("app.routers.conversation_routes.get_provider", lambda number: provider)
    monkeypatch.setattr("app.routers.number_routes.waha_provider", lambda: provider)
    monkeypatch.setattr("app.services.media_store.get_provider", lambda number: provider)
    return provider


@pytest.fixture()
def client():
    from app.services import ratelimit

    ratelimit.reset()
    Base.metadata.drop_all(engine)  # base limpia en cada test
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def auth(client):
    r = client.post("/auth/login", data={"username": "admin@test.com", "password": "admin-pass"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture()
def number(client, auth, fake_provider):
    r = client.post("/numbers", json={"session_name": "ventas1", "label": "Ventas 1"}, headers=auth)
    assert r.status_code == 201
    return r.json()


def waha_event(session="ventas1", event="message.any", **payload):
    return {"event": event, "session": session, "payload": payload}
