"""Links automáticos por landing: el servicio landing-links pide la lista e informa el estado."""
import pytest

from app.config import get_settings
from app.services import landing_links
from tests.test_landings import make, working_number

API = "/internal/landing-links"
SECRET = {"X-Agent-Secret": "agente-secreto"}
URL = "https://login.tailscale.com/a/abc123"


@pytest.fixture(autouse=True)
def links_on(monkeypatch):
    monkeypatch.setenv("LANDING_LINKS_SECRET", "agente-secreto")
    get_settings.cache_clear()
    landing_links.reset()
    yield
    get_settings.cache_clear()
    landing_links.reset()


def report(client, text):
    return client.post(f"{API}/status", content=text, headers={**SECRET, "Content-Type": "text/plain"})


def test_agent_endpoints_need_the_secret(client, monkeypatch):
    assert client.get(API).status_code == 403
    assert client.get(API, headers={"X-Agent-Secret": "otro"}).status_code == 403
    assert report(client, "").status_code == 200
    monkeypatch.setenv("LANDING_LINKS_SECRET", "")
    get_settings.cache_clear()
    assert client.get(API, headers=SECRET).status_code == 404  # apagado: ni existe


def test_list_has_every_landing_without_own_domain(client, auth):
    a, b = make(client, auth), make(client, auth)
    client.patch(f"/landings/{b['id']}", json={"domain": "promo.midominio.com"}, headers=auth)
    r = client.get(API, headers=SECRET)
    assert r.text.splitlines() == ["ok", a["slug"]]


def test_link_lifecycle_from_approval_to_online(client, auth, number):
    working_number(number)
    a, other = make(client, auth), make(client, auth)
    slug = a["slug"]

    # sin noticias del servicio
    assert client.get(f"/landings/{a['id']}", headers=auth).json()["link_state"] == "agent_offline"

    # nodo nuevo: el panel muestra el link para aprobarlo
    report(client, f"{slug} needs_login - {URL}\n")
    out = client.get(f"/landings/{a['id']}", headers=auth).json()
    assert out["link_state"] == "needs_login" and out["link_auth_url"] == URL
    assert out["public_url"].endswith(f"/l/{slug}")  # todavía el link compartido

    # aprobado: el link pasa a ser el propio y en ese host solo existe esta landing
    host = f"{slug}.tail3eb56f.ts.net"
    report(client, f"{slug} online {host}. -\n{other['slug']} starting - -\n")
    out = client.get(f"/landings/{a['id']}", headers=auth).json()
    assert out["link_state"] == "online" and out["link_auth_url"] is None
    assert out["public_url"] == f"https://{host}"
    page = client.get("/l/_by-host", headers={"Host": host})
    assert page.status_code == 200 and "Escribinos por WhatsApp" in page.text
    assert client.get(f"/l/{other['slug']}", headers={"Host": host}).status_code == 404

    # reinicio del servicio ("starting"): se conserva el link que andaba
    report(client, f"{slug} starting - -\n")
    assert client.get("/l/_by-host", headers={"Host": host}).status_code == 200

    # cambio de ruta: el link viejo deja de valer hasta que el nodo nuevo esté activo
    client.patch(f"/landings/{a['id']}", json={"slug": "nueva-ruta"}, headers=auth)
    assert client.get("/l/_by-host", headers={"Host": host}).status_code == 404


def test_report_ignores_bad_lines(client, auth):
    a = make(client, auth)
    report(client, f"{a['slug']} needs_login - https://evil.example/a\nNOPE online x -\n../x online a.b -\n")
    out = client.get(f"/landings/{a['id']}", headers=auth).json()
    assert out["link_state"] == "needs_login" and out["link_auth_url"] is None


def test_own_domain_cannot_take_another_landings_auto_link(client, auth):
    a, b = make(client, auth), make(client, auth)
    report(client, f"{a['slug']} online {a['slug']}.tail3eb56f.ts.net -\n")
    r = client.patch(f"/landings/{b['id']}", json={"domain": f"{a['slug']}.tail3eb56f.ts.net"}, headers=auth)
    assert r.status_code == 409


def test_connected_but_not_published_is_not_shown_as_the_link(client, auth):
    a = make(client, auth)
    report(client, f"{a['slug']} needs_https {a['slug']}.otra-red.ts.net -\n")
    out = client.get(f"/landings/{a['id']}", headers=auth).json()
    assert out["link_state"] == "needs_https"
    assert out["public_url"].endswith(f"/l/{a['slug']}")  # sigue el link compartido, que sí funciona
