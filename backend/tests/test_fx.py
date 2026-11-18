import json

import httpx
import pytest
from sqlalchemy import create_engine, inspect, text

from app.config import get_settings
from app.db import add_missing_columns
from app.services import fx, meta_capi
from tests.test_tracking import HOOK, inbound

BLUE_JSON = {"moneda": "USD", "casa": "blue", "nombre": "Blue", "compra": 1230,
             "venta": 1250, "fechaActualizacion": "2026-11-17T20:57:00.000Z"}


class FakeBlueApi:
    """Reemplaza a dolarapi.com: cuenta llamadas y puede simular caídas."""

    def __init__(self, venta=1250):
        self.calls = 0
        self.down = False
        self.venta = venta

    def client(self):
        def handler(request: httpx.Request) -> httpx.Response:
            assert str(request.url) == fx.BLUE_URL
            self.calls += 1
            if self.down:
                return httpx.Response(503, text="Service Unavailable")
            return httpx.Response(200, json={**BLUE_JSON, "venta": self.venta})
        return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture()
def settings_env(monkeypatch):
    def apply(**env):
        for k, v in env.items():
            if v is None:
                monkeypatch.delenv(k, raising=False)
            else:
                monkeypatch.setenv(k, v)
        get_settings.cache_clear()
    apply(META_CONVERT_TO_USD="true", USD_BLUE_FALLBACK_RATE=None, USD_RATE_CACHE_MINUTES="30")
    yield apply
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture()
def blue(monkeypatch, settings_env):
    api = FakeBlueApi()
    monkeypatch.setattr(fx, "_new_client", api.client)
    return api


@pytest.fixture()
def clock(monkeypatch):
    now = {"t": 1000.0}
    monkeypatch.setattr(fx, "_clock", lambda: now["t"])
    return now


@pytest.fixture()
def conv_id(client, auth, number, monkeypatch):
    monkeypatch.setattr("app.routers.tracking_routes.send_event", lambda event_id: None)
    client.post(HOOK, json=inbound("hola"))
    return client.get("/conversations", headers=auth).json()[0]["id"]


def sale(client, auth, conv_id, **body):
    r = client.post(f"/conversations/{conv_id}/sale", json=body, headers=auth)
    assert r.status_code == 200
    return client.get("/conversions", headers=auth).json()[0]


# --- conversión y redondeo -------------------------------------------------------------------

def test_sale_in_ars_is_sent_to_meta_in_usd(client, auth, conv_id, blue, monkeypatch):
    ev = sale(client, auth, conv_id, value=15000)  # sin moneda: META_DEFAULT_CURRENCY=ARS
    assert ev["value"] == 12.0 and ev["currency"] == "USD"
    assert ev["original_value"] == 15000 and ev["original_currency"] == "ARS" and ev["fx_rate"] == 1250
    assert ev["status"] == "pending"

    monkeypatch.setenv("META_PIXEL_ID", "PIX1")
    monkeypatch.setenv("META_ACCESS_TOKEN", "TOKEN")
    get_settings.cache_clear()
    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"events_received": 1})

    meta_capi.send_event(ev["id"], client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert captured["body"]["data"][0]["custom_data"] == {"currency": "USD", "value": 12.0}


def test_rounding_to_two_decimals():
    assert fx.ars_to_usd(1000, 1605) == 0.62      # 0.6230...
    assert fx.ars_to_usd(2025, 1000) == 2.03      # mitad: hacia arriba (round() de float daría 2.02)
    assert fx.ars_to_usd(12345.67, 1250) == 9.88  # 9.876536
    assert fx.ars_to_usd(0, 1250) == 0.0


def test_usd_input_is_not_converted(client, auth, conv_id, blue):
    ev = sale(client, auth, conv_id, value=50, currency="usd")
    assert ev["value"] == 50 and ev["currency"] == "USD" and ev["fx_rate"] is None
    assert blue.calls == 0


def test_sale_without_amount_does_not_need_rate(client, auth, conv_id, blue):
    ev = sale(client, auth, conv_id)
    assert ev["value"] is None and ev["status"] == "pending" and blue.calls == 0


# --- caché y fallback ------------------------------------------------------------------------

def test_rate_is_cached_for_configured_minutes(blue, clock):
    assert fx.get_usd_blue().rate == 1250
    blue.venta = 1300
    clock["t"] += 29 * 60
    assert fx.get_usd_blue().rate == 1250 and blue.calls == 1   # dentro de los 30 min
    clock["t"] += 2 * 60
    q = fx.get_usd_blue()
    assert q.rate == 1300 and q.source == "dolarapi" and blue.calls == 2


def test_cache_used_across_sales(client, auth, conv_id, blue, clock):
    sale(client, auth, conv_id, value=1000)
    other_chat = inbound("otra", msg_id="true_in_2")
    other_chat["payload"]["from"] = "5491166660000@c.us"
    client.post(HOOK, json=other_chat)
    other = next(c["id"] for c in client.get("/conversations", headers=auth).json() if c["id"] != conv_id)
    sale(client, auth, other, value=2000)
    assert blue.calls == 1


def test_api_down_uses_last_known_rate(blue, clock):
    fx.get_usd_blue()
    blue.down = True
    clock["t"] += 31 * 60
    q = fx.get_usd_blue()
    assert q.rate == 1250 and q.source == "cache" and blue.calls == 2


def test_api_down_without_cache_uses_env_fallback(client, auth, conv_id, blue, settings_env):
    settings_env(USD_BLUE_FALLBACK_RATE="1500")
    blue.down = True
    ev = sale(client, auth, conv_id, value=3000)
    assert ev["value"] == 2.0 and ev["fx_rate"] == 1500 and ev["status"] == "pending"
    r = client.get("/fx/usd-blue", headers=auth).json()
    assert r["rate"] == 1500 and r["source"] == "fallback"


def test_bad_json_from_api_counts_as_failure(monkeypatch, settings_env):
    settings_env(USD_BLUE_FALLBACK_RATE="1400")
    monkeypatch.setattr(fx, "_new_client", lambda: httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"venta": None}))))
    assert fx.get_usd_blue().source == "fallback"


# --- sin cotización alguna -------------------------------------------------------------------

def test_no_rate_at_all_marks_failed_and_does_not_send(client, auth, number, blue, monkeypatch):
    sent = []
    monkeypatch.setattr("app.routers.tracking_routes.send_event", lambda event_id: sent.append(event_id))
    blue.down = True
    client.post(HOOK, json=inbound("hola"))
    conv_id = client.get("/conversations", headers=auth).json()[0]["id"]
    ev = sale(client, auth, conv_id, value=15000)
    assert sent == []
    assert ev["status"] == "failed" and ev["value"] is None
    assert ev["original_value"] == 15000 and ev["original_currency"] == "ARS"
    assert "USD_BLUE_FALLBACK_RATE" in ev["response"]
    assert client.get("/fx/usd-blue", headers=auth).status_code == 503

    # Reintento sin cotización: sigue fallando con mensaje claro
    r = client.post(f"/conversions/{ev['id']}/retry", headers=auth)
    assert r.status_code == 503 and "dólar blue" in r.json()["detail"]
    # Vuelve la API: el reintento convierte y encola el envío
    blue.down = False
    r = client.post(f"/conversions/{ev['id']}/retry", headers=auth)
    assert r.status_code == 200
    assert r.json()["status"] == "pending" and r.json()["value"] == 12.0 and r.json()["fx_rate"] == 1250
    assert sent == [ev["id"]]


# --- conversión desactivada ------------------------------------------------------------------

def test_convert_disabled_behaves_as_before(client, auth, conv_id, blue, settings_env):
    settings_env(META_CONVERT_TO_USD="false")
    ev = sale(client, auth, conv_id, value=15000)
    assert ev["value"] == 15000 and ev["currency"] == "ARS"
    assert ev["original_value"] is None and ev["fx_rate"] is None
    assert blue.calls == 0
    assert client.get("/fx/usd-blue", headers=auth).json()["enabled"] is False


# --- endpoint y migración --------------------------------------------------------------------

def test_fx_endpoint_requires_login(client, auth, blue):
    assert client.get("/fx/usd-blue").status_code == 401
    r = client.get("/fx/usd-blue", headers=auth).json()
    assert r["rate"] == 1250 and r["source"] == "dolarapi" and r["enabled"] is True
    assert r["updated_at"].startswith("2026-11-17T20:57")


def test_add_missing_columns_keeps_existing_rows():
    eng = create_engine("sqlite://")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE conversion_events (id INTEGER PRIMARY KEY, value FLOAT)"))
        conn.execute(text("INSERT INTO conversion_events (id, value) VALUES (1, 99.5)"))
    add_missing_columns(eng)
    add_missing_columns(eng)  # idempotente
    cols = {c["name"] for c in inspect(eng).get_columns("conversion_events")}
    assert {"original_value", "original_currency", "fx_rate"} <= cols
    with eng.connect() as conn:
        assert conn.execute(text("SELECT value FROM conversion_events WHERE id = 1")).scalar() == 99.5
