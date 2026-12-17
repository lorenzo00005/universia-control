from tests.conftest import waha_event

HOOK = "/webhooks/waha/hook-secret"
CHAT = "5491155550000@c.us"
JPEG = b"\xff\xd8\xff\xe0fake-jpeg"


def image_event(msg_id="false_img_1", url="http://localhost:3000/api/files/ventas1/false_img_1.jpeg", mime="image/jpeg"):
    media = {"url": url, "mimetype": mime, "filename": None} if url else None
    return waha_event(id=msg_id, timestamp=1_700_000_000, **{"from": CHAT, "fromMe": False, "to": "x@c.us"},
                      body="", hasMedia=True, media=media, _data={"pushName": "Juan"})


def first_message(client, auth):
    conv = client.get("/conversations", headers=auth).json()[0]
    return conv, client.get(f"/conversations/{conv['id']}/messages", headers=auth).json()[0]


def test_image_is_saved_on_webhook_and_served(client, auth, number, fake_provider):
    fake_provider.files["/api/files/ventas1/false_img_1.jpeg"] = JPEG
    assert client.post(HOOK, json=image_event()).status_code == 200
    fake_provider.files.clear()  # WAHA ya la borró: tiene que salir de la copia del backend

    conv, msg = first_message(client, auth)
    assert conv["last_message_preview"] == "[imagen]"
    assert msg["has_media"] and msg["media_mimetype"] == "image/jpeg"

    url = f"/conversations/{conv['id']}/messages/{msg['id']}/media"
    assert client.get(url).status_code == 401
    r = client.get(url, headers=auth)
    assert r.status_code == 200
    assert r.content == JPEG
    assert r.headers["content-type"] == "image/jpeg"


def test_missing_image_is_downloaded_again_from_whatsapp(client, auth, number, fake_provider):
    client.post(HOOK, json=image_event(url=None))  # webhook sin archivo (o mensaje viejo)
    conv, msg = first_message(client, auth)
    url = f"/conversations/{conv['id']}/messages/{msg['id']}/media"
    assert client.get(url, headers=auth).status_code == 404

    fake_provider.media["false_img_1"] = {"url": "http://waha:3000/api/files/ventas1/re.jpeg", "mimetype": "image/jpeg"}
    fake_provider.files["/api/files/ventas1/re.jpeg"] = JPEG
    r = client.get(url, headers=auth)
    assert r.status_code == 200 and r.content == JPEG


def test_unsafe_types_are_downloads_not_inline(client, auth, number, fake_provider):
    fake_provider.files["/api/files/ventas1/x.html"] = b"<script>alert(1)</script>"
    client.post(HOOK, json=image_event(url="http://localhost:3000/api/files/ventas1/x.html", mime="text/html"))
    conv, msg = first_message(client, auth)
    r = client.get(f"/conversations/{conv['id']}/messages/{msg['id']}/media", headers=auth)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/octet-stream"
    assert "attachment" in r.headers["content-disposition"]


def test_media_from_other_conversation_is_404(client, auth, number, fake_provider):
    fake_provider.files["/api/files/ventas1/false_img_1.jpeg"] = JPEG
    client.post(HOOK, json=image_event())
    conv, msg = first_message(client, auth)
    assert client.get(f"/conversations/{conv['id'] + 1}/messages/{msg['id']}/media", headers=auth).status_code == 404


def test_file_url_outside_waha_files_is_rejected():
    import pytest

    from app.services.providers import ProviderError, WahaProvider

    with pytest.raises(ProviderError):
        WahaProvider("http://waha:3000", "k").download_file("http://evil/api/sessions", 1000)
