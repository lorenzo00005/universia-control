"""Ajuste "Aprender de": de qué tipo de número aprende el modo aprendizaje."""
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import BotObservation, BotPhrase, BotShadowLog, BotShadowQueue, BotSuggestion, BotTimingStat, Message
from app.services import bot_ai, bot_learning, bot_suggestions
from tests.test_bot import incoming, outgoing, save_aliases
from tests.test_bot_learning import chat, count, crunch, learn, set_kind, shadow

QUESTION = "hacen envios a rosario"
OPTIONS = [("principal", {"principal"}), ("publicidad", {"publicidad"}), ("ambos", {"principal", "publicidad"})]


@pytest.fixture()
def asked(client, auth, number, monkeypatch):
    """Alias cargados y una IA falsa que anota lo que le llega."""
    texts: list[str] = []
    monkeypatch.setattr(bot_ai, "classify", lambda new, **_: texts.extend(new) or bot_ai.AiResult())
    save_aliases(client, auth)
    return texts


def choose(client, auth, value):
    r = client.patch("/bot/learning", json={"learn_from": value}, headers=auth)
    assert r.status_code == 200 and r.json()["learn_from"] == value


def kinds_logged():
    with SessionLocal() as db:
        return set(db.scalars(select(BotShadowLog.number_kind)))


def test_default_ignores_ads_completely(client, auth, number, asked):
    assert client.get("/bot/learning", headers=auth).json()["learn_from"] == "principal"
    set_kind(client, auth, number, "publicidad")
    incoming(client, QUESTION, wait=False)
    outgoing(client, "si, por correo")
    chat([(0, "in", QUESTION), (30, "op", "si, por correo")], "publicidad")
    assert count(BotShadowQueue) == 0 and shadow() == 0
    learn(client, auth)
    assert client.get("/bot/learning", headers=auth).json()["history"]["total"] == 0
    for model in (BotShadowLog, BotObservation, BotSuggestion):
        assert count(model) == 0
    assert asked == [] and count(Message) == 4  # los chats se guardan igual en el CRM


@pytest.mark.parametrize("value,expected", OPTIONS)
def test_live_observation(client, auth, number, asked, value, expected):
    choose(client, auth, value)
    for i, kind in enumerate(("principal", "publicidad")):
        set_kind(client, auth, number, kind)
        incoming(client, f"{QUESTION} {kind}", chat=f"549110000000{i}@c.us", wait=False)
        shadow()
    assert kinds_logged() == expected
    assert {t.split()[-1] for t in asked} == expected


@pytest.mark.parametrize("value,expected", OPTIONS)
def test_history(client, auth, asked, value, expected):
    choose(client, auth, value)
    for kind in ("principal", "publicidad"):
        chat([(0, "in", QUESTION), (30, "op", "si, por correo")], kind)
    learn(client, auth)
    assert kinds_logged() == expected
    assert client.get("/bot/learning", headers=auth).json()["history"]["total"] == len(expected)
    assert count(BotObservation) == len(expected) and asked == []  # el historial va solo con reglas


@pytest.mark.parametrize("value,expected", OPTIONS)
def test_improve_with_ai_only_gets_allowed_groups(client, auth, asked, monkeypatch, value, expected):
    monkeypatch.setattr(get_settings(), "deepseek_api_key", "clave-de-prueba")
    choose(client, auth, "ambos")
    for kind in ("principal", "publicidad"):
        chat([(0, "in", QUESTION), (30, "op", "si, por correo")], kind)
    learn(client, auth)
    choose(client, auth, value)
    sent = []
    assert client.get("/bot/learning/improve", headers=auth).json()["groups"] == len(expected)
    client.post("/bot/learning/improve", headers=auth)
    bot_suggestions.improve(lambda groups: sent.extend(groups) or [])
    assert {g["alcance"] for g in sent} == expected


def test_the_current_type_counts(client, auth, number, asked):
    incoming(client, QUESTION, wait=False)
    set_kind(client, auth, number, "publicidad")  # cambió antes de leer la ráfaga
    assert shadow() == 0 and asked == [] and count(BotShadowQueue) == 0
    learn(client, auth)
    assert count(BotShadowLog) == 0
    set_kind(client, auth, number, "principal")
    incoming(client, QUESTION, chat="5491100000009@c.us", wait=False)
    assert shadow() == 1 and kinds_logged() == {"principal"}


def test_answers_of_ads_chats_are_not_read_after_the_change(client, auth, asked):
    choose(client, auth, "ambos")
    chat([(0, "in", QUESTION), (30, "op", "si, por correo")], "publicidad")
    client.post("/bot/learning/history", json={"days": 90}, headers=auth)
    bot_learning.history_step()
    choose(client, auth, "principal")  # quedó anotado, sin la respuesta del equipo
    assert bot_learning.observe() == 0 and count(BotObservation) == 0 and count(BotShadowLog) == 1


def test_changing_the_setting_deletes_nothing(client, auth, asked):
    choose(client, auth, "ambos")
    for kind in ("principal", "publicidad", "publicidad"):
        chat([(0, "in", QUESTION), (30, "op", "si, por correo")], kind)
    learn(client, auth)
    before = [count(m) for m in (BotShadowLog, BotObservation, BotSuggestion)]
    choose(client, auth, "principal")
    crunch()
    assert [count(m) for m in (BotShadowLog, BotObservation, BotSuggestion)] == before
    assert client.get("/bot/learning", headers=auth).json()["ads"] == {"observations": 2, "suggestions": 1}


def test_delete_only_ads_data(client, auth, asked):
    choose(client, auth, "ambos")
    for kind in ("principal", "publicidad"):
        chat([(0, "in", QUESTION), (30, "op", "si, por correo")], kind)
        chat([(0, "in", "tirame el numerito"), (30, "op", "sol.tarde")], kind)
    learn(client, auth)
    with SessionLocal() as db:  # una ya decidida: no se vuelve a proponer
        row = db.scalar(select(BotSuggestion).where(BotSuggestion.scope == "publicidad", BotSuggestion.type == "frase"))
        row.status = "rechazada"
        db.commit()
    messages, phrases = count(Message), count(BotPhrase)
    assert client.get("/bot/learning", headers=auth).json()["ads"] == {"observations": 2, "suggestions": 1}
    assert client.delete("/bot/learning/publicidad", headers=auth).status_code == 204
    data = client.get("/bot/learning", headers=auth).json()
    assert data["ads"] == {"observations": 0, "suggestions": 0} and data["history"] is not None
    assert kinds_logged() == {"principal"} and count(BotObservation) == 2
    with SessionLocal() as db:
        assert set(db.scalars(select(BotTimingStat.number_kind))) == {"principal"}
        assert sorted(db.execute(select(BotSuggestion.scope, BotSuggestion.status)).tuples()) == [
            ("principal", "pendiente"), ("principal", "pendiente"), ("publicidad", "rechazada")]
    assert (count(Message), count(BotPhrase)) == (messages, phrases)


def test_setting_is_validated_and_admin_only(client, auth):
    assert client.patch("/bot/learning", json={"learn_from": "todos"}, headers=auth).status_code == 422
    assert client.delete("/bot/learning/publicidad").status_code == 401
