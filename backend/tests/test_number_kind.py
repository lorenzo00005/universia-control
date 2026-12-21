from sqlalchemy import create_engine, inspect, text

from app.db import SessionLocal, add_missing_columns
from app.models import User
from app.security import hash_password
from tests.conftest import waha_event

HOOK = "/webhooks/waha/hook-secret"


def test_new_number_is_principal(number):
    assert number["kind"] == "principal"


def test_admin_moves_number_between_kinds(client, auth, number):
    url = f"/numbers/{number['id']}"
    r = client.patch(url, json={"kind": "publicidad"}, headers=auth)
    assert r.status_code == 200 and r.json()["kind"] == "publicidad"
    assert client.get("/numbers", headers=auth).json()[0]["kind"] == "publicidad"
    assert client.patch(url, json={}, headers=auth).json()["kind"] == "publicidad"  # sin cambios
    assert client.patch(url, json={"kind": "otro"}, headers=auth).status_code == 422
    assert client.patch("/numbers/999", json={"kind": "principal"}, headers=auth).status_code == 404


def test_operator_cannot_change_kind(client, number):
    with SessionLocal() as db:
        db.add(User(email="op@test.com", name="Op", hashed_password=hash_password("op-pass"), role="operator"))
        db.commit()
    token = client.post("/auth/login", data={"username": "op@test.com", "password": "op-pass"}).json()["access_token"]
    r = client.patch(f"/numbers/{number['id']}", json={"kind": "publicidad"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403


def test_conversations_filtered_by_kind(client, auth, number, fake_provider):
    other = client.post("/numbers", json={"session_name": "ads1", "label": "Ads"}, headers=auth).json()
    client.patch(f"/numbers/{other['id']}", json={"kind": "publicidad"}, headers=auth)
    for i, session in enumerate(("ventas1", "ads1")):
        client.post(HOOK, json=waha_event(session=session, id=f"m{i}", timestamp=1_700_000_000, fromMe=False,
                                          body="hola", hasMedia=False, **{"from": "5491155550000@c.us"}))
    assert len(client.get("/conversations", headers=auth).json()) == 2
    ads = client.get("/conversations?number_kind=publicidad", headers=auth).json()
    assert [c["number_id"] for c in ads] == [other["id"]]
    main = client.get("/conversations?number_kind=principal", headers=auth).json()
    assert [c["number_id"] for c in main] == [number["id"]]


def test_existing_database_gets_kind_column():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE whatsapp_numbers (id INTEGER PRIMARY KEY, label VARCHAR(120))"))
        conn.execute(text("INSERT INTO whatsapp_numbers (label) VALUES ('viejo')"))
    add_missing_columns(engine)
    add_missing_columns(engine)  # repetir no falla
    assert "kind" in {c["name"] for c in inspect(engine).get_columns("whatsapp_numbers")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT kind FROM whatsapp_numbers")).scalar() == "principal"
