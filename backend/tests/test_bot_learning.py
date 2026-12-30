"""Modo aprendizaje. Sin red ni esperas reales: reloj, sleep, proveedor e IA son falsos."""
import asyncio
import json
import random
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, inspect, select, text

from app.config import get_settings
from app.db import SessionLocal, add_missing_columns
from app.models import (
    BotFaq,
    BotLearningJob,
    BotObservation,
    BotOutbox,
    BotPhrase,
    BotShadowLog,
    BotShadowQueue,
    BotSuggestion,
    BotTimingStat,
    Contact,
    Conversation,
    Message,
    User,
    WhatsAppNumber,
    utcnow,
)
from app.security import hash_password
from app.services import bot, bot_ai, bot_ai_client, bot_brain, bot_learning, bot_rules, bot_suggestions, bot_timing
from app.services.bot_learning_worker import LearningWorker
from app.services.bot_privacy import gives_alias, has_masked_data, mask
from app.services.bot_shifts import current_shift
from app.services.bot_worker import BotWorker, typing_seconds
from app.services.hub import hub
from tests.test_bot import (  # noqa: F401  (fixtures y ayudas del bot)
    CHAT,
    Clock,
    Runner,
    bot_on,
    incoming,
    inline,
    outgoing,
    save_aliases,
)

CBU = "0000003100010000000001"
KINDS = ("publicidad", "principal")


# ---------- ayudas ----------


@pytest.fixture()
def learning(client, auth, number, monkeypatch):
    """Bot apagado, alias cargados y sin IA: el sistema solo observa."""
    monkeypatch.setattr(bot_ai, "classify", lambda new, **_: bot_ai.AiResult())
    save_aliases(client, auth)
    client.patch("/bot/learning", json={"learn_from": "ambos"}, headers=auth)
    return number


def set_kind(client, auth, number, kind):
    assert client.patch(f"/numbers/{number['id']}", json={"kind": kind}, headers=auth).status_code == 200


def shadow(seconds=11, **kwargs):
    """Pasa la espera de la ráfaga y la analiza, como el worker de aprendizaje."""
    now = utcnow() + timedelta(seconds=seconds)
    with SessionLocal() as db:
        due = bot_learning.due_shadows(db, now)
    return sum(bot_learning.shadow_burst(c, now=now, rng=random.Random(1), **kwargs) for c in due)


def rows(model):
    with SessionLocal() as db:
        return db.scalars(select(model).order_by(*inspect(model).primary_key)).all()


def count(model):
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(model))


_ids = iter(range(1, 1_000_000))


def chat(script, kind="principal", start=None):
    """Crea una conversación ya ocurrida. script: (segundos desde el inicio, quién, texto). Quién: in | op | bot."""
    start = start or utcnow() - timedelta(days=2)
    n = next(_ids)
    with SessionLocal() as db:
        number = db.scalar(select(WhatsAppNumber).where(WhatsAppNumber.session_name == f"s-{kind}"))
        if number is None:
            number = WhatsAppNumber(session_name=f"s-{kind}", label=kind, kind=kind, status="WORKING")
            db.add(number)
            db.flush()
        contact = Contact(number_id=number.id, chat_id=f"54911{n}@c.us", name=f"Cliente {n}")
        db.add(contact)
        db.flush()
        conversation = Conversation(number_id=number.id, contact_id=contact.id, bot_active=False)
        db.add(conversation)
        db.flush()
        for seconds, who, body in script:
            at = start + timedelta(seconds=seconds)
            db.add(Message(
                conversation_id=conversation.id, direction="in" if who == "in" else "out", body=body, is_bot=who == "bot", created_at=at,
            ))
            db.flush()
            conversation.last_message_at = at
        db.commit()
        return conversation.id


def learn(client, auth, days=90):
    """Analiza el historial entero y hace las cuentas, como lo haría el worker."""
    assert client.post("/bot/learning/history", json={"days": days}, headers=auth).status_code == 202
    while bot_learning.history_step():
        pass
    crunch()


def crunch(now=None):
    while bot_learning.observe(now) == bot_learning.OBSERVE_BATCH:
        pass
    with SessionLocal() as db:
        bot_suggestions.refresh(db)
    bot_learning.refresh_timing(now)


def observation(conversation_id):
    with SessionLocal() as db:
        return db.scalars(
            select(BotObservation).join(BotShadowLog, BotShadowLog.id == BotObservation.log_id)
            .where(BotShadowLog.conversation_id == conversation_id).order_by(BotShadowLog.id)
        ).all()


def suggestions(client, auth, **params):
    return client.get("/bot/learning/suggestions", params=params, headers=auth).json()


def classify(message, kind=None):
    with SessionLocal() as db:
        return bot_brain.understand(
            db, [bot_brain.Incoming(message)], bot_brain.Context(), lambda *_, **__: bot_ai.AiResult(), number_kind=kind
        )


# ---------- la regla de oro ----------


def test_learning_only_observes(client, auth, learning, monkeypatch, fake_provider):
    """No encola, no toca la conversación, no llama a WhatsApp y no emite eventos."""
    def forbidden(*_, **__):
        raise AssertionError("el modo aprendizaje no puede hacer esto")

    incoming(client, "hola", wait=False)
    incoming(client, "me pasas el alias", wait=False)
    outgoing(client, "sol.manana")
    incoming(client, "esto es una estafa", wait=False)  # al bot de verdad lo haría derivar

    def snapshot():
        with SessionLocal() as db:
            return {
                name: [tuple(r) for r in db.execute(text(f"SELECT * FROM {name} ORDER BY id"))]
                for name in ("conversations", "messages", "contacts", "whatsapp_numbers", "bot_phrases", "bot_faqs", "bot_decisions")
            }

    before = snapshot()
    monkeypatch.setattr(hub, "broadcast", forbidden)
    monkeypatch.setattr("app.services.providers.WahaProvider.__init__", forbidden)
    for name in ("app.services.bot_worker.get_provider", "app.services.media_store.get_provider"):
        monkeypatch.setattr(name, forbidden)

    clock = Clock()
    worker = LearningWorker(clock=clock, sleep=None, rng=random.Random(1), run=inline)
    clock.now += timedelta(seconds=11)
    asyncio.run(worker.tick())
    client.post("/bot/learning/history", json={}, headers=auth)
    clock.now += timedelta(hours=7)
    asyncio.run(worker.tick())

    assert snapshot() == before
    assert count(BotOutbox) == 0 and fake_provider.sent == []
    assert [r.intent for r in rows(BotShadowLog)] == ["pide_alias", "reclamo"]
    assert [r.result for r in rows(BotObservation)] == ["coincide", "sin_respuesta"]


def test_learning_modules_cannot_send():
    """Ni siquiera importan con qué mandar o avisar."""
    from app.services import bot_learning_worker, bot_privacy

    for module in (bot_learning, bot_suggestions, bot_timing, bot_privacy, bot_learning_worker):
        assert not {"hub", "get_provider", "BotOutbox", "bot"} & set(vars(module)), module.__name__


def test_burst_is_logged_once_with_what_the_bot_would_say(client, auth, learning):
    set_kind(client, auth, learning, "publicidad")
    incoming(client, "hola", wait=False)
    assert shadow(seconds=5) == 0  # todavía puede seguir escribiendo
    incoming(client, "me pasas el alias", wait=False)
    assert shadow() == 1 and shadow() == 0
    row = rows(BotShadowLog)[0]
    assert (row.text, row.intent, row.source, row.mode, row.number_kind) == (
        "hola\nme pasas el alias", "pide_alias", "regla", "sombra", "publicidad")
    assert "[alias]" in row.would_reply and "sol." not in row.would_reply
    set_kind(client, auth, learning, "principal")
    assert rows(BotShadowLog)[0].number_kind == "publicidad"  # copia al momento


def test_reply_during_the_wait_splits_the_burst(client, auth, learning):
    incoming(client, "alias", wait=False)
    outgoing(client, "sol.manana")
    incoming(client, "gracias", wait=False)
    assert shadow() == 2
    assert [r.intent for r in rows(BotShadowLog)] == ["pide_alias", "agradecimiento"]


def test_active_bot_is_logged_without_asking_twice(client, auth, bot_on, monkeypatch):
    asked = []
    monkeypatch.setattr(bot_ai, "classify", lambda new, **_: asked.append(new) or bot_ai.AiResult())
    incoming(client, "tirame el numerito", wait=False)
    with SessionLocal() as db:  # mientras el bot no la analizó, el aprendizaje espera
        assert bot_learning.due_shadows(db, utcnow() + timedelta(seconds=11)) == []
    now = utcnow() + timedelta(seconds=11)
    with SessionLocal() as db:
        for conversation_id in bot.due_bursts(db, now, [], 10):
            bot.handle_burst(conversation_id, now=now, rng=random.Random(3))
    assert shadow() == 0
    assert [(r.mode, r.source) for r in rows(BotShadowLog)] == [("activo", "nada")]
    assert len(asked) == 1 and count(BotShadowQueue) == 0


def test_learning_failure_does_not_stop_the_bot(client, auth, bot_on, monkeypatch):
    def boom(*_, **__):
        raise RuntimeError("x")

    monkeypatch.setattr(bot_learning, "_add_log", boom)
    monkeypatch.setattr(bot_learning, "is_learning", lambda *_: True)
    incoming(client, "alias")
    assert [r.kind for r in rows(BotOutbox)] == ["saludo", "alias"]
    monkeypatch.setattr(bot_learning, "is_learning", boom)
    incoming(client, "hola", chat="5491100000001@c.us", wait=False)  # el webhook responde igual
    assert count(Message) == 2


def test_switches_turn_learning_off(client, auth, learning):
    client.patch("/bot/learning", json={"enabled": False}, headers=auth)
    incoming(client, "alias", wait=False)
    assert count(BotShadowQueue) == 0
    client.patch("/bot/learning", json={"enabled": True}, headers=auth)
    assert client.patch(f"/numbers/{learning['id']}", json={"learning_enabled": False}, headers=auth).json()["learning_enabled"] is False
    incoming(client, "alias", wait=False)
    assert count(BotShadowQueue) == 0
    client.patch(f"/numbers/{learning['id']}", json={"learning_enabled": True}, headers=auth)
    incoming(client, "alias", wait=False)
    client.patch("/bot/learning", json={"enabled": False}, headers=auth)  # se apagó durante la espera
    assert shadow() == 0 and count(BotShadowQueue) == 0


def test_failed_analysis_is_dropped(client, learning, monkeypatch):
    incoming(client, "alias", wait=False)
    monkeypatch.setattr(bot_brain, "rehearse", lambda *_, **__: 1 / 0)
    clock = Clock()
    clock.now += timedelta(seconds=11)
    asyncio.run(LearningWorker(clock=clock, run=inline).tick())
    assert count(BotShadowQueue) == 0 and count(BotShadowLog) == 0


# ---------- alcance ----------


def test_phrase_scope(client, auth, learning):
    phrase = "tirame el numerito"
    for kind in (None, *KINDS):
        assert classify(phrase, kind).intent == "otra_cosa"
    r = client.post("/bot/phrases", json={"intent": "pide_alias", "phrase": phrase, "scope": "publicidad"}, headers=auth)
    assert r.status_code == 201 and r.json()["scope"] == "publicidad"
    assert [classify(phrase, k).intent for k in KINDS] == ["pide_alias", "otra_cosa"]
    assert classify(phrase).intent == "otra_cosa"
    body = {"messages": [phrase]}
    assert client.post("/bot/test", json=body, headers=auth).json()["intent"] == "otra_cosa"
    assert client.post("/bot/test", json={**body, "number_kind": "publicidad"}, headers=auth).json()["intent"] == "pide_alias"

    r = client.post("/bot/phrases", json={"intent": "pide_alias", "phrase": phrase}, headers=auth)
    assert r.status_code == 201 and r.json()["scope"] == "todos"
    assert [classify(phrase, k).intent for k in KINDS] == ["pide_alias", "pide_alias"]
    r = client.post("/bot/phrases", json={"intent": "pide_alias", "phrase": phrase, "scope": "principal"}, headers=auth)
    assert r.status_code == 409  # ya vale para todos


def test_scoped_phrase_beats_the_general_one(client, auth, learning):
    """En publicidad "hola" puede ser el pedido; en los principales sigue siendo un saludo."""
    client.post("/bot/phrases", json={"intent": "pide_alias", "phrase": "hola", "scope": "publicidad"}, headers=auth)
    assert [classify("Hola!", k).intent for k in KINDS] == ["pide_alias", "saludo"]


def test_faq_scope_and_real_bot(client, auth, bot_on):
    faq = {"title": "Promo", "examples": ["contame de la promo"], "answer": "Es un 2x1", "scope": "publicidad"}
    created = client.post("/bot/faqs", json=faq, headers=auth).json()
    assert [classify("contame de la promo", k).intent for k in KINDS] == ["faq", "otra_cosa"]
    kept = client.put(f"/bot/faqs/{created['id']}", json={**faq, "scope": None}, headers=auth).json()
    assert kept["scope"] == "publicidad"  # quien no manda el alcance no lo cambia
    incoming(client, "contame de la promo")  # número principal
    assert [r.kind for r in rows(BotOutbox)] == ["no_entendi"]
    set_kind(client, auth, bot_on, "publicidad")
    incoming(client, "contame de la promo", chat="5491100000002@c.us")
    assert [r.kind for r in rows(BotOutbox)][1:] == ["saludo", "faq"]


def test_stats_and_suggestions_are_separate_by_kind(client, auth, learning):
    for _ in range(2):
        chat([(0, "in", "tirame el numerito"), (30, "op", "sol.tarde")], "publicidad")
    chat([(0, "in", "alias"), (30, "op", "sol.tarde")], "principal")
    learn(client, auth)
    data = client.get("/bot/learning", headers=auth).json()
    ads, main = data["cards"]
    assert (ads["number_kind"], ads["observed"], ads["agreement"], ads["coverage"], ads["precision"]) == ("publicidad", 2, 0, 0, None)
    assert (main["number_kind"], main["observed"], main["agreement"], main["coverage"], main["precision"]) == ("principal", 1, 1, 1, 1)
    assert data["pending"] == 1 == client.get("/bot/learning/pending", headers=auth).json()["count"]
    assert [(s["scope"], s["support"]) for s in suggestions(client, auth)] == [("publicidad", 2)]
    assert suggestions(client, auth, kind="principal") == []
    assert [d["number_kind"] for d in client.get("/bot/learning/disagreements", headers=auth).json()] == ["publicidad"] * 2
    assert client.get("/bot/learning/disagreements?kind=principal", headers=auth).json() == []


# ---------- observaciones ----------


@pytest.mark.parametrize("script,result,gave", [
    ([(0, "in", "me pasas el alias"), (40, "op", "sol.tarde")], "coincide", True),
    ([(0, "in", "gracias"), (40, "op", "de nada!")], "coincide", False),
    ([(0, "in", "tirame el numerito"), (40, "op", "dale, sol.tarde")], "desacuerdo", True),
    ([(0, "in", "me pasas el alias"), (40, "op", "esperame un minuto")], "desacuerdo", False),
    ([(0, "in", "me pasas el alias")], "sin_respuesta", False),
    ([(0, "in", "me pasas el alias"), (6 * 3600, "op", "sol.tarde")], "coincide", True),
    ([(0, "in", "me pasas el alias"), (6 * 3600 + 1, "op", "sol.tarde")], "sin_respuesta", False),
    ([(0, "in", "me pasas el alias"), (40, "op", "Hola!"), (50, "op", "sol.tarde")], "coincide", True),  # una sola respuesta
])
def test_results(client, auth, learning, script, result, gave):
    conversation = chat(script)
    learn(client, auth)
    found = observation(conversation)
    assert [(o.result, o.gave_alias) for o in found] == [(result, gave)]


def test_observation_details(client, auth, learning):
    conversation = chat([(0, "in", "a qué hora abren"), (45, "op", "de 9 a 21, llamame al 11 5555-4444")])
    with SessionLocal() as db:
        db.scalar(select(Message).where(Message.conversation_id == conversation, Message.direction == "out")).sent_by = 1
        db.commit()
    learn(client, auth)
    seen = observation(conversation)[0]
    assert (seen.seconds, seen.chars, seen.operator_id) == (45, 34, 1)
    assert seen.response == "de 9 a 21, llamame al [teléfono]"


def test_bot_replies_are_not_the_team(client, auth, learning):
    now = utcnow()
    chat([(0, "in", "alias"), (20, "bot", "sol.tarde")], start=now - timedelta(days=1))
    learn(client, auth)
    assert count(BotShadowLog) == 0  # la contestó el bot: no hay nada que comparar


def test_waits_for_an_answer_before_deciding(client, auth, learning):
    start = utcnow() - timedelta(minutes=10)
    conversation = chat([(0, "in", "alias")], start=start)
    learn(client, auth)
    assert observation(conversation) == []  # quedan casi 6 horas para que contesten
    crunch(start + timedelta(hours=6, minutes=1))
    assert observation(conversation)[0].result == "sin_respuesta"


def test_answer_belongs_to_the_last_burst(client, auth, learning):
    """"hola" ... "tirame el numerito" → alias: el pedido fue el segundo mensaje, no el saludo."""
    first = chat([(0, "in", "hola"), (60, "in", "tirame el numerito"), (90, "op", "sol.tarde")])
    chat([(0, "in", "hola"), (60, "in", "tirame el numerito"), (90, "op", "sol.tarde")])
    asked = chat([(0, "in", "alias"), (60, "in", "estas ahi amigo"), (90, "op", "sol.tarde")])
    learn(client, auth)
    assert [o.direct for o in observation(first)] == [False, True]
    assert [o.result for o in observation(asked)] == ["coincide", "coincide"]  # ya lo había detectado
    assert [s["content"]["phrase"] for s in suggestions(client, auth, singles=True)] == ["tirame el numerito"]


ALIASES = ["sol.tarde", "Luna Mp"]


@pytest.mark.parametrize("message,expected", [
    ("anotá SOL.TARDE", True), ("es luna mp", True), (f"cbu {CBU}", True), ("00000031 00010000000001", True),
    ("casa.perro.luna", True), ("Es Casa.Perro.Luna.", True), ("mi-casa.perro.mp te paso", True),
    ("hola todo bien", False), ("sol.tardes", False), ("son 10.000.000", False), ("c.b.u.", False), ("te transferí 5000...", False),
    ("ana.maria.lopez@mail.com", False), ("entrá a www.pagina.com.ar", False), ("ok.dale", False),
])
def test_alias_detection(message, expected):
    assert gives_alias(message, ALIASES) is expected


@pytest.mark.parametrize("message,expected", [
    ("mi dni es 30123456", "mi dni es [teléfono]"), ("código 123456", "código [número]"), ("quiero cargar 5000", "quiero cargar 5000"),
    ("dni 30.123.456", "dni [teléfono]"), (f"va a {CBU} dale", "va a [cbu] dale"), ("soy ana.lopez@mail.com.ar", "soy [mail]"),
    ("llamame al +54 9 11 5555-4444", "llamame al [teléfono]"), ("(011) 4555-6666", "[teléfono]"), ("al SOL.tarde?", "al [alias]?"),
    ("te mando a casa.perro.luna", "te mando a [alias]"), ("usuario: ana5 Contraseña: hola1234", "usuario: ana5 Contraseña: [clave]"), ("nos vemos 20/12/2026", "nos vemos 20/12/2026"),
])
def test_mask(message, expected):
    assert mask(message, ALIASES) == expected
    assert has_masked_data(expected) is (expected != message)


# ---------- sugerencias ----------


def test_phrase_needs_two_conversations(client, auth, learning):
    one = chat([(0, "in", "Tirame el numerito!!"), (20, "op", "sol.tarde"), (300, "in", "tirame el numerito"), (320, "op", "sol.tarde")])
    learn(client, auth)
    assert suggestions(client, auth) == []  # dos veces, pero la misma persona
    assert [s["support"] for s in suggestions(client, auth, singles=True)] == [1]
    chat([(0, "in", "tirame el númerito"), (20, "op", "sol.tarde")])
    learn(client, auth)
    found = suggestions(client, auth)
    assert [(s["type"], s["intent"], s["scope"], s["support"], s["content"]["phrase"]) for s in found] == [
        ("frase", "pide_alias", "principal", 2, "tirame el numerito")]
    assert len(observation(one)) == 2


def approve(client, auth, suggestion, **body):
    return client.post(f"/bot/learning/suggestions/{suggestion['id']}/approve", json=body, headers=auth)


@pytest.mark.parametrize("message", ["tirame el numerito", "buenas amigo"])  # la segunda ya era un saludo
def test_approving_a_phrase_changes_the_classification(client, auth, learning, message):
    for _ in range(2):
        chat([(0, "in", message), (20, "op", "sol.tarde")], "publicidad")
    learn(client, auth)
    before = classify(message, "principal").intent
    assert classify(message, "publicidad").intent != "pide_alias"
    assert count(BotSuggestion) == 1 and before != "pide_alias"  # proponer no cambia nada
    assert approve(client, auth, suggestions(client, auth)[0]).status_code == 204
    assert classify(message, "publicidad").intent == "pide_alias"
    assert classify(message, "principal").intent == before
    row = rows(BotSuggestion)[0]
    assert (row.status, row.decided_by) == ("aprobada", 1) and row.decided_at
    crunch()
    assert suggestions(client, auth, singles=True) == []


def test_edit_before_approving(client, auth, learning):
    for _ in range(2):
        chat([(0, "in", "tirame el numerito rey"), (20, "op", "sol.tarde")], "publicidad")
    learn(client, auth)
    found = suggestions(client, auth)[0]
    assert approve(client, auth, found, phrase="tirame el numerito", scope="todos").status_code == 204
    assert [classify("tirame el numerito", k).intent for k in KINDS] == ["pide_alias"] * 2
    assert approve(client, auth, found).status_code == 409


def test_rejected_is_not_proposed_again(client, auth, learning):
    script = [(0, "in", "tirame el numerito"), (20, "op", "sol.tarde")]
    question = [(0, "in", "hacen envios a rosario"), (20, "op", "si, por correo")]
    for _ in range(3):
        chat(script), chat(question)
    learn(client, auth)
    found = suggestions(client, auth)
    assert {s["type"] for s in found} == {"frase", "faq"}
    for s in found:
        assert client.post(f"/bot/learning/suggestions/{s['id']}/reject", headers=auth).status_code == 204
    chat(script), chat([(0, "in", "hacen envios a rosario?? hoy"), (20, "op", "si")])
    learn(client, auth)
    assert suggestions(client, auth, singles=True) == []
    client.delete("/bot/learning", headers=auth)  # ni siquiera borrando los datos
    learn(client, auth)
    assert suggestions(client, auth, singles=True) == []
    assert count(BotPhrase) == sum(len(v) for v in bot_rules.SEED.values()) and count(BotFaq) == 0


def test_question_groups(client, auth, learning):
    asked = ["hacen envios a rosario", "hacen envios a rosario?", "hola hacen envios a rosario"]
    for i, message in enumerate(asked[:2]):
        chat([(0, "in", message), (20, "op", f"si, respuesta {i}")], start=utcnow() - timedelta(days=5 - i))
    chat([(0, "in", "venden ropa de abrigo"), (20, "op", "no")])
    learn(client, auth)
    assert suggestions(client, auth, singles=True) == []  # hacen falta 3
    chat([(0, "in", asked[2]), (20, "op", "Sí! Escribinos al 1155554444")], start=utcnow() - timedelta(days=1))
    learn(client, auth)
    found = suggestions(client, auth)
    assert len(found) == 1 and (found[0]["type"], found[0]["support"], found[0]["scope"]) == ("faq", 3, "principal")
    content = found[0]["content"]
    assert content["title"] == "Hacen envios a rosario" and len(content["examples"]) == 2  # sin repetidos
    assert content["answer"] == "Sí! Escribinos al [teléfono]"  # la más reciente

    r = approve(client, auth, found[0])
    assert r.status_code == 422 and "tapados" in r.json()["detail"]  # nunca le llega una marca a un cliente
    assert approve(client, auth, found[0], answer="Sí, por correo").status_code == 204
    assert client.get("/bot/faqs", headers=auth).json()[0]["scope"] == "principal"
    assert [classify("hacen envios a rosario", k).intent for k in KINDS] == ["otra_cosa", "faq"]


def test_jaccard():
    words = bot_suggestions.words
    assert bot_suggestions.jaccard(words("a b c d"), words("A, b c!")) == 0.75
    assert bot_suggestions.jaccard(words(""), words("")) == 0


def test_nothing_personal_is_stored(client, auth, learning):
    secrets = ["1155554444", "ana@mail.com", CBU, "casa.perro.luna", "sol.tarde"]
    for _ in range(3):
        chat([(0, "in", "pasa el numerito a " + " o ".join(secrets)), (20, "op", "va: " + " y ".join(secrets))])
        chat([(0, "in", "mandan catalogo a ana@mail.com"), (20, "op", "si, a ana@mail.com")])
    learn(client, auth)
    assert count(BotSuggestion) == 2
    with SessionLocal() as db:
        for table in ("bot_shadow_log", "bot_observations", "bot_suggestions"):
            stored = str([tuple(r) for r in db.execute(text(f"SELECT * FROM {table}"))])
            assert not [s for s in secrets if s in stored], table


def test_correct_from_disagreements(client, auth, learning):
    chat([(0, "in", "tirame el numerito 30123456"), (20, "op", "sol.tarde")], "publicidad")
    learn(client, auth)
    row = client.get("/bot/learning/disagreements", headers=auth).json()[0]
    r = client.post(f"/bot/learning/logs/{row['id']}/correct", json={"intent": "pide_alias"}, headers=auth)
    assert r.json()["corrected_to"] == "pide_alias"
    assert [classify("tirame el numerito", k).intent for k in KINDS] == ["pide_alias", "otra_cosa"]


# ---------- tiempos ----------


def test_percentiles():
    assert [bot_timing.percentile([10, 20, 30, 40, 50], q) for q in (0.25, 0.5, 0.75)] == [20, 30, 40]
    assert bot_timing.percentile([1, 2], 0.5) == 1.5 and bot_timing.percentile([7], 0.75) == 7


NOON = datetime(2026, 12, 21, 12, 0, tzinfo=timezone(timedelta(hours=-3)))  # turno mañana


def pace(now=NOON, kind="principal"):
    with SessionLocal() as db:
        return bot_timing.real_pace(db, kind, now)


def test_timing_needs_30_samples_and_the_switch(client, auth, learning, monkeypatch):
    monkeypatch.setattr("app.routers.bot_learning_routes.utcnow", lambda: NOON + timedelta(days=1))
    monkeypatch.setattr(bot_learning, "utcnow", lambda: NOON + timedelta(days=1))
    for i in range(29):
        chat([(0, "in", "gracias"), (20 + i, "op", "x" * 60)], start=NOON)
    learn(client, auth)
    client.patch("/bot/learning", json={"use_real_timing": True}, headers=auth)
    assert rows(BotTimingStat)[0].samples == 29 and pace() is None
    chat([(0, "in", "gracias"), (49, "op", "x" * 60)], start=NOON)
    learn(client, auth)
    stat = client.get("/bot/learning", headers=auth).json()["timing"][0]
    assert (stat["number_kind"], stat["shift"], stat["samples"]) == ("principal", "mañana", 30)
    assert (stat["seconds_p25"], stat["seconds_p50"], stat["seconds_p75"]) == (27.25, 34.5, 41.75)
    found = pace()
    assert found.delay == (27.25, 41.75) and found.speed == (stat["cps_p25"], stat["cps_p75"])
    assert pace(kind="publicidad") is None and pace(NOON + timedelta(hours=8)) is None  # otro tipo, otro turno
    client.patch("/bot/learning", json={"use_real_timing": False}, headers=auth)
    assert pace() is None


def add_stat(kind="principal", seconds=(30, 40, 50), cps=(2.0, 3.0, 4.0), samples=30):
    with SessionLocal() as db:
        for shift in ("mañana", "tarde", "noche"):
            db.add(BotTimingStat(
                number_kind=kind, shift=shift, samples=samples, seconds_p25=seconds[0], seconds_p50=seconds[1], seconds_p75=seconds[2],
                cps_p25=cps[0], cps_p50=cps[1], cps_p75=cps[2]))
        db.commit()


@pytest.mark.parametrize("seconds,delay", [((1, 2, 3), (5, 5)), ((1, 60, 9000), (5, 180)), ((900, 950, 990), (180, 180))])
def test_timing_limits(client, auth, learning, seconds, delay):
    add_stat(seconds=seconds)
    client.patch("/bot/learning", json={"use_real_timing": True}, headers=auth)
    assert pace().delay == delay


def test_typing_limits():
    rng = random.Random(1)
    assert typing_seconds("x" * 30, rng, (3.0, 3.0)) == 10
    assert typing_seconds("x", rng, (3.0, 3.0)) == 2 and typing_seconds("x" * 900, rng, (0.01, 0.02)) == 20
    assert typing_seconds("x" * 900, rng) == 12  # sin tiempos reales, como siempre


@pytest.mark.parametrize("real", [True, False])
def test_bot_uses_real_or_current_delays(client, auth, bot_on, real):
    add_stat(seconds=(100, 110, 120), samples=30 if real else 29)
    client.patch("/bot/learning", json={"use_real_timing": True}, headers=auth)
    runner = Runner()
    incoming(client, "alias", wait=False)
    runner.advance(11)
    item = rows(BotOutbox)[0]
    waited = (bot_brain.as_utc(item.not_before) - bot_brain.as_utc(item.created_at)).total_seconds()
    assert 100 <= waited <= 120 if real else 8 <= waited <= 45
    runner.advance(300)
    typed = next(s for s in runner.slept)
    assert len(runner.waha.texts) == 2
    assert len(runner.waha.texts[0]) / typed <= 4.01 if real else typed <= 5.1


# ---------- historial ----------


def snapshot_logs():
    return [(r.id, r.conversation_id, r.text, r.intent, r.mode, r.source) for r in rows(BotShadowLog)]


def test_history_is_idempotent_and_uses_rules_only(client, auth, learning, monkeypatch):
    monkeypatch.setattr(bot_ai, "classify", lambda *_, **__: pytest.fail("el historial no usa IA"))
    chat([(0, "in", "hola"), (3, "in", "me pasas el alias"), (60, "op", "sol.tarde"), (90, "in", "algo rarisimo che")])
    chat([(0, "in", "alias")], start=utcnow() - timedelta(days=60))
    learn(client, auth, days=30)
    first = snapshot_logs()
    assert [r[2:] for r in first] == [
        ("hola\nme pasas el alias", "pide_alias", "historial", "historial"), ("algo rarisimo che", "otra_cosa", "historial", "historial")]
    observed = count(BotObservation)
    learn(client, auth, days=30)
    assert snapshot_logs() == first and count(BotObservation) == observed
    learn(client, auth)
    assert len(snapshot_logs()) == 3
    assert client.get("/bot/learning", headers=auth).json()["history"] == {
        "status": "terminado", "days": 90, "done": 2, "total": 2, "added": 1, "error": None}


def test_history_does_not_repeat_what_was_seen_live(client, auth, learning):
    incoming(client, "alias", wait=False)
    shadow()
    client.post("/bot/learning/history", json={}, headers=auth)
    bot_learning.history_step(utcnow() + timedelta(minutes=5))
    assert [r.mode for r in rows(BotShadowLog)] == ["sombra"]


def test_history_pauses_and_resumes(client, auth, learning, monkeypatch):
    ids = [chat([(0, "in", "alias"), (30, "op", "sol.tarde")]) for _ in range(5)]
    client.post("/bot/learning/history", json={}, headers=auth)
    assert client.post("/bot/learning/history", json={}, headers=auth).status_code == 409
    assert bot_learning.history_step(limit=2) is True
    assert client.post("/bot/learning/history/pause", headers=auth).json() == {
        "status": "pausado", "days": 90, "done": 2, "total": 5, "added": 2, "error": None}
    assert bot_learning.history_step(limit=2) is False and count(BotShadowLog) == 2

    client.post("/bot/learning/history/resume", headers=auth)
    clock, real = Clock(), bot_learning._rehearse_and_log
    monkeypatch.setattr(bot_learning, "_rehearse_and_log", lambda *_, **__: 1 / 0)
    asyncio.run(LearningWorker(clock=clock, run=inline).tick())  # se corta a mitad de camino
    job = client.get("/bot/learning", headers=auth).json()["history"]
    assert job["status"] == "error" and job["done"] == 2 and "reanudar" in job["error"]
    monkeypatch.setattr(bot_learning, "_rehearse_and_log", real)
    client.post("/bot/learning/history/resume", headers=auth)
    asyncio.run(LearningWorker(clock=clock, run=inline).tick())  # otro proceso, después de reiniciar
    assert [r.conversation_id for r in rows(BotShadowLog)] == ids
    job = client.get("/bot/learning", headers=auth).json()["history"]
    assert (job["status"], job["done"], job["added"]) == ("terminado", 5, 5)
    assert count(BotObservation) == 5  # al terminar hace las cuentas sin esperar 5 minutos
    assert client.post("/bot/learning/history/resume", headers=auth).status_code == 409


# ---------- tarea periódica, retención y borrado ----------


def test_observe_works_in_batches(client, auth, learning):
    for _ in range(3):
        chat([(0, "in", "alias"), (30, "op", "sol.tarde")])
    client.post("/bot/learning/history", json={}, headers=auth)
    bot_learning.history_step()
    assert [bot_learning.observe(limit=2) for _ in range(3)] == [2, 1, 0]


def test_schedule(client, learning, monkeypatch):
    calls = []
    monkeypatch.setattr(bot_learning, "observe", lambda now: calls.append("observa") or 0)
    monkeypatch.setattr(bot_learning, "apply_retention", lambda now: calls.append("limpia"))
    clock = Clock()
    worker = LearningWorker(clock=clock, run=inline)
    for minutes in (0, 4, 1, 60 * 24):
        clock.now += timedelta(minutes=minutes)
        asyncio.run(worker.tick())
        calls.append("|")
    assert calls == ["limpia", "observa", "|", "|", "observa", "|", "limpia", "observa", "|"]


def test_serve_loop_survives_errors(client, learning):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 3:
            raise asyncio.CancelledError

    async def run(fn, *args):
        if len(slept) == 1:
            raise RuntimeError("x")
        return fn(*args)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(LearningWorker(sleep=sleep, run=run).serve())
    assert slept == [2.0] * 3


def test_retention(client, auth, learning):
    chat([(0, "in", "alias"), (30, "op", "sol.tarde")], start=utcnow() - timedelta(days=40))
    recent = chat([(0, "in", "alias"), (30, "op", "sol.tarde")], start=utcnow() - timedelta(days=10))
    learn(client, auth)
    assert bot_learning.apply_retention() == 0
    client.patch("/bot/learning", json={"retention_days": 30}, headers=auth)
    assert bot_learning.apply_retention() == 1
    assert [r.conversation_id for r in rows(BotShadowLog)] == [recent] and count(BotObservation) == 1
    assert count(Message) == 4  # los chats no se tocan
    assert client.post("/bot/learning/history", json={"days": 90}, headers=auth).json()["days"] == 30


def test_wipe(client, auth, learning):
    for _ in range(2):
        chat([(0, "in", "tirame el numerito"), (30, "op", "sol.tarde")])
    learn(client, auth)
    incoming(client, "alias", wait=False)
    assert client.delete("/bot/learning", headers=auth).status_code == 204
    for model in (BotShadowLog, BotObservation, BotSuggestion, BotTimingStat, BotShadowQueue, BotLearningJob):
        assert count(model) == 0, model
    assert count(Message) == 5 and count(BotPhrase) > 0


# ---------- IA para mejorar sugerencias ----------


@pytest.fixture()
def questions(client, auth, learning):
    """Tres maneras de preguntar lo mismo que por palabras no se juntan."""
    for message in ("hacen envios a rosario", "mandan paquetes al interior", "llegan hasta cordoba capital"):
        chat([(0, "in", message + " 1155554444"), (20, "op", "si, por correo. Consultas a ana@mail.com")])
    learn(client, auth)


@pytest.fixture()
def key(monkeypatch):
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "clave-de-prueba")


def test_ai_is_only_called_by_hand(client, auth, questions, key):
    calls = []

    def ask(groups):
        calls.append(groups)
        return [{"ids": [g["id"] for g in groups], "titulo": "Envíos", "respuesta": "Sí, por correo. Consultas a [mail]"}]

    clock = Clock()
    worker = LearningWorker(clock=clock, ask=ask, run=inline)
    for _ in range(3):
        clock.now += timedelta(hours=30)
        asyncio.run(worker.tick())
    preview = client.get("/bot/learning/improve", headers=auth).json()
    assert calls == [] and (preview["groups"], preview["records"]) == (3, 3) and 0 < preview["cost_usd"] < 0.01

    assert client.post("/bot/learning/improve", headers=auth).json()["status"] == "corriendo"
    assert client.post("/bot/learning/improve", headers=auth).status_code == 409
    asyncio.run(worker.tick())
    asyncio.run(worker.tick())
    assert len(calls) == 1
    sent = json.dumps(calls[0], ensure_ascii=False)
    assert "1155554444" not in sent and "ana@mail.com" not in sent and "[mail]" in sent

    found = suggestions(client, auth)  # juntas llegan al mínimo de 3 conversaciones
    assert [(s["content"]["title"], s["support"], s["improved"]) for s in found] == [("Envíos", 3, True)]
    assert len(found[0]["content"]["examples"]) == 3 and count(BotFaq) == 0  # sigue siendo un borrador
    crunch()
    assert suggestions(client, auth)[0]["content"]["title"] == "Envíos"  # el recálculo no lo pisa
    assert approve(client, auth, found[0], answer="Sí, por correo").status_code == 204
    assert {r.status for r in rows(BotSuggestion)} == {"aprobada"}
    assert classify("mandan paquetes al interior", "principal").intent == "faq"


def test_ai_respects_the_limit(client, auth, learning, key):
    with SessionLocal() as db:
        for i in range(230):
            db.add(BotSuggestion(
                type="faq", scope="principal", intent="faq", key=f"k{i}", support=i, examples=[],
                content={"title": "t", "examples": [f"m{i}"] * 9, "answer": "r"}))
        db.commit()
    assert client.get("/bot/learning/improve", headers=auth).json()["groups"] == 200
    sizes = []
    client.post("/bot/learning/improve", headers=auth)
    bot_suggestions.improve(lambda groups: sizes.append((len(groups), max(len(g["mensajes"]) for g in groups))) or [])
    assert sizes == [(200, 5)]


@pytest.mark.parametrize("answer", [
    [{"ids": [999], "titulo": "x", "respuesta": "y"}], [{"ids": [], "titulo": "x", "respuesta": "y"}],
    [{"ids": [1], "titulo": " ", "respuesta": "y"}], [{"nada": 1}], RuntimeError("clave-de-prueba"),
])
def test_ai_bad_output_changes_nothing(client, auth, questions, key, caplog, answer):
    def ask(_):
        if isinstance(answer, Exception):
            raise answer
        return answer

    before = suggestions(client, auth), [(r.content, r.merged_into) for r in rows(BotSuggestion)]
    client.post("/bot/learning/improve", headers=auth)
    bot_suggestions.improve(ask)
    assert (suggestions(client, auth), [(r.content, r.merged_into) for r in rows(BotSuggestion)]) == before
    assert client.get("/bot/learning", headers=auth).json()["improve"]["status"] in ("terminado", "error")
    assert "clave-de-prueba" not in caplog.text


def test_ai_needs_a_key_and_is_not_retried_after_a_restart(client, auth, questions, monkeypatch):
    r = client.post("/bot/learning/improve", headers=auth)
    assert r.status_code == 422 and "BOT_AI_PROVIDER" in r.json()["detail"]
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "clave-de-prueba")
    client.post("/bot/learning/improve", headers=auth)
    LearningWorker._recover()
    assert client.get("/bot/learning", headers=auth).json()["improve"]["status"] == "error"


def test_ai_request(client, monkeypatch, key):
    requests = []

    class Stream:
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def get_final_message(self):
            return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text='{"sugerencias": []}')],
                                   usage=SimpleNamespace(input_tokens=5, output_tokens=2))

    fake = SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: requests.append(kw) or Stream()))
    monkeypatch.setattr(bot_ai_client, "_anthropic", lambda key, timeout: fake)
    assert bot_suggestions.ask_ai([{"id": 1}]) == []
    assert requests[0]["model"] == "claude-haiku-5-5"
    assert json.loads(requests[0]["messages"][0]["content"]) == {"grupos": [{"id": 1}]}


# ---------- listo para encender, permisos y migración ----------


def test_ready_threshold(client, auth, learning):
    client.patch("/bot/learning", json={"ready_conversations": 4, "ready_percent": 75}, headers=auth)

    def main_card():
        return client.get("/bot/learning", params={"days": 1}, headers=auth).json()["cards"][1]

    for _ in range(3):
        chat([(0, "in", "alias"), (30, "op", "sol.tarde")])
    learn(client, auth)
    card = main_card()
    assert (card["ready"], card["ready_compared"], card["progress"]) == (False, 3, 0.75)  # faltan conversaciones
    chat([(0, "in", "tirame el numerito"), (30, "op", "sol.tarde")])
    chat([(0, "in", "alias")])  # sin respuesta: no cuenta para el umbral
    learn(client, auth)
    card = main_card()
    assert (card["ready"], card["ready_compared"], card["ready_agreement"], card["progress"]) == (True, 4, 0.75, 1)
    assert card["observed"] == 0  # el período elegido no cambia el umbral
    chat([(0, "in", "tirame el numerito"), (30, "op", "sol.tarde")])
    learn(client, auth)
    assert main_card()["ready"] is False  # bajó del porcentaje
    state = client.get("/bot", headers=auth).json()
    assert state["enabled"] is False  # es informativo


def test_defaults(client, auth):
    data = client.get("/bot/learning", headers=auth).json()
    assert (data["enabled"], data["retention_days"], data["ready_percent"], data["ready_conversations"], data["use_real_timing"]) == (
        True, 90, 95, 200, False)
    assert data["history"] is None and [c["progress"] for c in data["cards"]] == [0, 0]
    assert client.patch("/bot/learning", json={"retention_days": 0}, headers=auth).status_code == 422


def test_admin_only(client, auth):
    with SessionLocal() as db:
        db.add(User(email="op@test.com", name="Op", hashed_password=hash_password("op-pass"), role="operator"))
        db.commit()
    token = client.post("/auth/login", data={"username": "op@test.com", "password": "op-pass"}).json()["access_token"]
    operator = {"Authorization": f"Bearer {token}"}
    for method, path in (("GET", ""), ("DELETE", ""), ("GET", "/suggestions"), ("GET", "/disagreements"), ("POST", "/improve"), ("POST", "/history")):
        assert client.request(method, f"/bot/learning{path}", headers=operator).status_code == 403


def test_migration_adds_columns_and_indexes(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/vieja.db")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE bot_phrases (id INTEGER PRIMARY KEY, normalized VARCHAR(300))"))
        conn.execute(text("CREATE TABLE messages (id INTEGER PRIMARY KEY, conversation_id INTEGER, created_at TIMESTAMP)"))
        conn.execute(text("CREATE TABLE bot_settings (id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO bot_phrases VALUES (1, 'alias')"))
        conn.execute(text("INSERT INTO bot_settings VALUES (1)"))
    add_missing_columns(engine)
    add_missing_columns(engine)  # repetir no falla
    with engine.begin() as conn:
        assert conn.execute(text("SELECT scope FROM bot_phrases")).scalar() == "todos"
        assert tuple(conn.execute(text("SELECT learning_enabled, learning_retention_days, use_real_timing FROM bot_settings")).one()) == (1, 90, 0)
    assert "ix_messages_conversation_created" in {i["name"] for i in inspect(engine).get_indexes("messages")}
