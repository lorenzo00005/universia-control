import httpx
import pytest

from app.config import get_settings
from app.db import SessionLocal
from app.models import ConversionEvent, Landing, WhatsAppNumber
from tests.test_tracking import CHAT, HOOK, inbound

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def make(client, auth, **extra):
    r = client.post("/landings", json={"name": "Clínica Sonrisa"}, headers=auth)
    assert r.status_code == 201, r.text
    landing = r.json()
    if extra:
        r = client.patch(f"/landings/{landing['id']}", json=extra, headers=auth)
        assert r.status_code == 200, r.text
        landing = r.json()
    return landing


def working_number(number):
    with SessionLocal() as db:
        n = db.get(WhatsAppNumber, number["id"])
        n.status, n.phone = "WORKING", "+54 9 11 0000-0000"
        db.commit()


def test_admin_only(client, auth):
    assert client.get("/landings").status_code == 401
    r = client.post("/landings", json={"name": "x"}, headers=auth)
    assert r.status_code == 201
    assert r.json()["slug"] == "x"


def test_slug_is_unique_and_auto(client, auth):
    a = make(client, auth)
    b = make(client, auth)
    assert a["slug"] == "clinica-sonrisa"
    assert b["slug"] == "clinica-sonrisa-2"
    r = client.patch(f"/landings/{b['id']}", json={"slug": a["slug"]}, headers=auth)
    assert r.status_code == 409


def test_page_escapes_text(client, auth):
    landing = make(client, auth)
    design = {"title": "<script>alert(1)</script>", "kicker": '"><img src=x onerror=alert(1)>', "benefits": ["<b>x</b>"]}
    r = client.put(f"/landings/{landing['id']}/design", json=design, headers=auth)
    assert r.status_code == 200, r.text
    html = client.get(f"/l/{landing['slug']}").text
    assert "<script>alert(1)" not in html
    assert "<img src=x" not in html
    assert "&lt;script&gt;alert(1)" in html


def test_design_rejects_bad_colors_and_images(client, auth):
    landing = make(client, auth)
    for bad in ({"bg_color": "red;}</style>"}, {"hero_url": "https://evil.test/x.png"}, {"logo_url": "/uploads/../x.png"}):
        r = client.put(f"/landings/{landing['id']}/design", json=bad, headers=auth)
        assert r.status_code == 422, bad


def test_paused_or_missing_is_404(client, auth):
    landing = make(client, auth)
    assert client.get(f"/l/{landing['slug']}").status_code == 200
    client.patch(f"/landings/{landing['id']}", json={"status": "paused"}, headers=auth)
    assert client.get(f"/l/{landing['slug']}").status_code == 404
    assert client.post(f"/l/{landing['slug']}/visit", json={}).status_code == 404
    assert client.get("/l/no-existe").status_code == 404


def test_page_headers_and_pixel(client, auth):
    landing = make(client, auth)
    r = client.get(f"/l/{landing['slug']}")
    assert r.headers["cache-control"] == "no-store"
    assert "noindex" in r.headers["x-robots-tag"]
    assert "fbevents.js" not in r.text
    client.patch(f"/landings/{landing['id']}/meta", json={"meta_pixel_id": "1234567890", "meta_access_token": "TOKEN-ABCD"}, headers=auth)
    assert "fbq('init','1234567890')" in client.get(f"/l/{landing['slug']}").text


def test_visit_then_go_builds_whatsapp_link(client, auth, number):
    working_number(number)
    landing = make(client, auth, wa_message="Hola, quiero turno. Código: {ref}")
    code = client.post(f"/l/{landing['slug']}/visit", json={"fbclid": "abc"}).json()["code"]
    r = client.post(f"/l/{landing['slug']}/go", json={"code": code, "name": "Ana"})
    assert r.status_code == 200
    url = r.json()["url"]
    assert url.startswith("https://wa.me/5491100000000?text=")
    assert f"%5B{code}%5D" in url
    assert "Ana" in url
    stats = client.get(f"/landings/{landing['id']}/stats", headers=auth).json()
    assert stats["views"] == 1 and stats["clicks"] == 1


def test_message_without_ref_appends_tag_and_nombre(client, auth, number):
    working_number(number)
    landing = make(client, auth, wa_message="Hola {nombre}")
    code = client.post(f"/l/{landing['slug']}/visit", json={}).json()["code"]
    url = client.post(f"/l/{landing['slug']}/go", json={"code": code, "name": "Luis"}).json()["url"]
    assert "Hola%20Luis" in url and f"%5B{code}%5D" in url


def test_go_without_available_number_is_503(client, auth, number):
    landing = make(client, auth)
    r = client.post(f"/l/{landing['slug']}/go", json={})
    assert r.status_code == 503


def test_go_respects_number_selection(client, auth, number):
    working_number(number)
    landing = make(client, auth, all_numbers=False, number_ids=[])
    assert client.post(f"/l/{landing['slug']}/go", json={}).status_code == 503
    client.patch(f"/landings/{landing['id']}", json={"number_ids": [number["id"]]}, headers=auth)
    assert client.post(f"/l/{landing['slug']}/go", json={}).status_code == 200


def test_code_from_another_landing_is_ignored(client, auth, number):
    working_number(number)
    a, b = make(client, auth), make(client, auth)
    code = client.post(f"/l/{a['slug']}/visit", json={}).json()["code"]
    url = client.post(f"/l/{b['slug']}/go", json={"code": code}).json()["url"]
    assert code not in url


def test_attribution_feeds_stats(client, auth, number):
    working_number(number)
    landing = make(client, auth)
    code = client.post(f"/l/{landing['slug']}/visit", json={}).json()["code"]
    client.post(f"/l/{landing['slug']}/go", json={"code": code})
    r = client.post(HOOK, json=inbound(f"Hola [{code}]"))
    assert r.status_code == 200
    stats = client.get(f"/landings/{landing['id']}/stats", headers=auth).json()
    assert stats["chats"] == 1
    assert stats["chat_rate"] == 1.0


def test_meta_token_is_masked_and_clearable(client, auth):
    landing = make(client, auth)
    r = client.patch(f"/landings/{landing['id']}/meta", json={"meta_pixel_id": "1234567890", "meta_access_token": "SECRET-TOKEN-9876"}, headers=auth)
    body = r.json()
    assert body["has_meta_token"] and body["meta_token_hint"] == "9876"
    assert "SECRET" not in r.text
    r = client.patch(f"/landings/{landing['id']}/meta", json={"clear_meta_token": True}, headers=auth)
    assert r.json()["has_meta_token"] is False


def test_upload_validates_content(client, auth):
    landing = make(client, auth)
    url = f"/landings/{landing['id']}/images?kind=logo"
    bad = client.post(url, files={"file": ("x.png", b"<html>", "image/png")}, headers=auth)
    assert bad.status_code == 415
    big = client.post(url, files={"file": ("x.png", PNG + b"0" * (5 * 1024 * 1024), "image/png")}, headers=auth)
    assert big.status_code == 413
    ok = client.post(url, files={"file": ("x.png", PNG, "image/png")}, headers=auth)
    assert ok.status_code == 201
    img = ok.json()["url"]
    assert client.get(img).status_code == 200
    r = client.put(f"/landings/{landing['id']}/design", json={"logo_url": img}, headers=auth)
    assert r.json()["design"]["logo_url"] == img


def test_unused_images_are_cleaned_up(client, auth):
    landing = make(client, auth)
    url = f"/landings/{landing['id']}/images?kind=hero"
    img = client.post(url, files={"file": ("x.png", PNG, "image/png")}, headers=auth).json()["url"]
    client.put(f"/landings/{landing['id']}/design", json={"hero_url": img}, headers=auth)
    assert client.get(img).status_code == 200
    client.put(f"/landings/{landing['id']}/design", json={}, headers=auth)
    assert client.get(img).status_code == 404


def test_preview_has_no_pixel_or_tracking(client, auth):
    landing = make(client, auth)
    client.patch(f"/landings/{landing['id']}/meta", json={"meta_pixel_id": "1234567890"}, headers=auth)
    saved = client.get(f"/landings/{landing['id']}/preview", headers=auth)
    assert "fbevents.js" not in saved.text and '"preview": true' in saved.text
    draft = client.post("/landings/preview", json={"design": {"title": "Borrador"}}, headers=auth)
    assert "Borrador" in draft.text and '"preview": true' in draft.text
    assert client.post("/landings/preview", json={"design": {}}).status_code == 401
    stats = client.get(f"/landings/{landing['id']}/stats", headers=auth).json()
    assert stats["views"] == 0


def test_duplicate_does_not_copy_token(client, auth):
    landing = make(client, auth)
    client.patch(f"/landings/{landing['id']}/meta", json={"meta_pixel_id": "1234567890", "meta_access_token": "TOK-1234"}, headers=auth)
    copy = client.post(f"/landings/{landing['id']}/duplicate", headers=auth).json()
    assert copy["status"] == "paused" and copy["meta_pixel_id"] == "1234567890"
    assert copy["has_meta_token"] is False


def test_delete_keeps_clicks(client, auth):
    landing = make(client, auth)
    client.post(f"/l/{landing['slug']}/visit", json={})
    assert client.delete(f"/landings/{landing['id']}", headers=auth).status_code == 204
    assert client.get("/landings", headers=auth).json() == []


def test_visit_rate_limit(client, auth):
    landing = make(client, auth)
    codes = [client.post(f"/l/{landing['slug']}/visit", json={}).status_code for _ in range(61)]
    assert codes[:60] == [201] * 60 and codes[60] == 429


def test_capi_uses_landing_credentials(client, auth, number, monkeypatch):
    working_number(number)
    monkeypatch.setenv("META_PIXEL_ID", "9999999999")
    monkeypatch.setenv("META_ACCESS_TOKEN", "GLOBAL-TOKEN")
    get_settings.cache_clear()
    landing = make(client, auth)
    client.patch(f"/landings/{landing['id']}/meta", json={
        "meta_pixel_id": "1234567890", "meta_access_token": "LANDING-TOKEN", "meta_test_event_code": "TEST777"}, headers=auth)
    code = client.post(f"/l/{landing['slug']}/visit", json={}).json()["code"]
    client.post(HOOK, json=inbound(f"Hola [{code}]"))
    seen = {}
    monkeypatch.setattr("app.routers.tracking_routes.send_event", lambda event_id: None)

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"events_received": 1})

    conv = client.get("/conversations", headers=auth).json()[0]["id"]
    from app.services import meta_capi
    monkeypatch.setattr(meta_capi.time, "sleep", lambda s: None)
    r = client.post(f"/conversations/{conv}/sale", json={"value": 100, "currency": "USD"}, headers=auth)
    assert r.status_code in (200, 201), r.text
    with SessionLocal() as db:
        event = db.query(ConversionEvent).first()
        meta_capi.send_event(event.id, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert "/1234567890/events" in seen["url"] and "LANDING-TOKEN" in seen["url"]
    assert "TEST777" in seen["body"]
    monkeypatch.delenv("META_PIXEL_ID"); monkeypatch.delenv("META_ACCESS_TOKEN")
    get_settings.cache_clear()
