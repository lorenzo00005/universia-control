"""Bot de atención. Sin red ni esperas reales: reloj, sleep, azar y proveedor son falsos."""
import asyncio
import json
import random
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, delete, select, text

from app.config import get_settings
from app.db import SessionLocal, add_missing_columns
from app.models import BotOutbox, Conversation, User, utcnow
from app.security import hash_password
from app.services import bot, bot_ai, bot_ai_client, bot_rules, bot_templates as tpl
from app.services.bot_shifts import current_shift
from app.services.bot_worker import BotWorker, typing_seconds
from app.services.providers import ProviderError
from tests.conftest import waha_event

HOOK = "/webhooks/waha/hook-secret"
CHAT = "5491155550000@c.us"


# ---------- ayudas ----------


class FakeWaha:
    """Proveedor falso: anota cada llamada en orden."""

    def __init__(self):
        self.calls: list[tuple[str, str, str | None]] = []
        self.missing: set[str] = set()
        self.send_error: str | None = None
        self.on_send = None

    def _note(self, name, chat_id, text=None):
        if name in self.missing:
            raise ProviderError("WAHA 404: Not Found")
        self.calls.append((name, chat_id, text))

    def send_seen(self, session, chat_id): self._note("seen", chat_id)
    def start_typing(self, session, chat_id): self._note("typing", chat_id)
    def stop_typing(self, session, chat_id): self._note("stop", chat_id)

    def send_text(self, session, chat_id, text):
        if self.send_error:
            raise ProviderError(self.send_error)
        self._note("text", chat_id, text)
        message_id = f"true_{chat_id}_BOT{len(self.calls)}"
        if self.on_send:
            self.on_send(chat_id, text, message_id)
        return message_id

    @property
    def texts(self):
        return [t for name, _, t in self.calls if name == "text"]


async def inline(fn, *args):
    return fn(*args)


class Clock:
    def __init__(self):
        self.now = utcnow()

    def __call__(self):
        return self.now


class Runner:
    """Corre el worker adelantando un reloj falso; `sleep` no espera de verdad."""

    def __init__(self, limit=3):
        self.clock, self.waha, self.slept, self.events = Clock(), FakeWaha(), [], []
        self.on_sleep = None
        self.worker = BotWorker(
            limit=limit, clock=self.clock, sleep=self._sleep, rng=random.Random(7),
            provider_for=lambda number: self.waha, broadcast=self._broadcast, run=inline,
        )

    async def _sleep(self, seconds):
        self.slept.append(seconds)
        self.clock.now += timedelta(seconds=seconds)
        if self.on_sleep:
            self.on_sleep(seconds)
        await asyncio.sleep(0)

    async def _broadcast(self, event):
        self.events.append(event)

    async def _drain(self):
        await self.worker.tick()
        while self.worker.active or self.worker.thinking:
            await asyncio.gather(*self.worker.active.values(), *self.worker.thinking.values())
            await asyncio.sleep(0)
            await self.worker.tick()

    def advance(self, seconds=600):
        self.clock.now += timedelta(seconds=seconds)
        asyncio.run(self._drain())


@pytest.fixture()
def bot_on(client, auth, number, monkeypatch):
    """Bot prendido en general y en el número, con un alias distinto por turno."""
    monkeypatch.setattr(bot_ai, "classify", lambda new, **_: bot_ai.AiResult())
    client.patch("/bot", json={"enabled": True}, headers=auth)
    client.patch(f"/numbers/{number['id']}", json={"bot_enabled": True}, headers=auth)
    client.post(HOOK, json=waha_event(event="session.status", status="WORKING"))
    save_aliases(client, auth)
    return number


def save_aliases(client, auth, aliases=("sol.manana", "sol.tarde", "sol.noche")):
    shifts = client.get("/bot", headers=auth).json()["shifts"]
    body = [{**s, "alias": a} for s, a in zip(shifts, aliases)]
    assert client.put("/bot/shifts", json=body, headers=auth).status_code == 200


_ids = iter(range(1, 100_000))


def settle(seconds=11):
    """El cliente dejó de escribir: analiza las ráfagas pendientes como lo haría el worker."""
    now, events = utcnow() + timedelta(seconds=seconds), []
    with SessionLocal() as db:
        due = bot.due_bursts(db, now, [], 100)
    for conversation_id in due:
        events += bot.handle_burst(conversation_id, now=now, rng=random.Random(3))
    return events


def incoming(client, body="hola", chat=CHAT, mime=None, ts=None, wait=True, **extra):
    """Llega un mensaje y, salvo `wait=False`, pasa la espera de la ráfaga. Devuelve los eventos del bot."""
    payload = {"from": chat, "fromMe": False, "to": "x@c.us", **extra}
    media = {"url": None, "mimetype": mime} if mime else None
    r = client.post(HOOK, json=waha_event(
        id=f"false_{chat}_IN{next(_ids)}", timestamp=ts or int(utcnow().timestamp()),
        body=body, hasMedia=bool(mime), media=media, **payload))
    assert r.json() == {"ok": True}
    return settle() if wait else []


def deliver_alias(chat=CHAT, minutes_ago=0):
    """Deja la conversación como si el alias ya se hubiera entregado."""
    with SessionLocal() as db:
        c = next(c for c in db.scalars(select(Conversation)) if c.contact.chat_id == chat)
        c.alias_sent, c.alias_shift, c.alias_sent_at = "sol.x", "tarde", utcnow() - timedelta(minutes=minutes_ago)
        db.commit()


def outgoing(client, body, chat=CHAT, msg_id=None):
    client.post(HOOK, json=waha_event(
        id=msg_id or f"true_{chat}_OUT{next(_ids)}", timestamp=int(utcnow().timestamp()),
        to=chat, fromMe=True, body=body, hasMedia=False))


def conv(client, auth, chat=CHAT):
    return next(c for c in client.get("/conversations", headers=auth).json() if c["contact"]["chat_id"] == chat)


def queue(status=None):
    with SessionLocal() as db:
        rows = db.scalars(select(BotOutbox).order_by(BotOutbox.id)).all()
        return [r for r in rows if status is None or r.status == status]


def kinds(status="pending"):
    return [r.kind for r in queue(status)]


# ---------- turnos ----------


@pytest.mark.parametrize("hour,minute,expected", [
    (6, 59, "noche"), (7, 0, "mañana"), (14, 59, "mañana"), (15, 0, "tarde"),
    (22, 59, "tarde"), (23, 0, "noche"), (0, 0, "noche"),
])
def test_shift_edges_in_buenos_aires(client, hour, minute, expected):
    now = datetime(2026, 12, 21, hour, minute, tzinfo=timezone(timedelta(hours=-3)))
    with SessionLocal() as db:
        assert current_shift(db, now).name == expected
        assert current_shift(db, now.astimezone(timezone.utc)).name == expected


def test_shift_uses_configured_timezone(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "bot_timezone", "UTC")
    with SessionLocal() as db:
        assert current_shift(db, datetime(2026, 12, 21, 7, 0, tzinfo=timezone.utc)).name == "mañana"
        monkeypatch.setattr(get_settings(), "bot_timezone", "No/Existe")  # vuelve a Buenos Aires
        assert current_shift(db, datetime(2026, 12, 21, 7, 0, tzinfo=timezone.utc)).name == "noche"


def test_shift_table_validation(client, auth):
    base = client.get("/bot", headers=auth).json()["shifts"]
    assert [(s["name"], s["start"], s["end"]) for s in base] == [
        ("mañana", "07:00", "15:00"), ("tarde", "15:00", "23:00"), ("noche", "23:00", "07:00")]
    put = lambda shifts: client.put("/bot/shifts", json=shifts, headers=auth).status_code
    assert put([{**base[0], "end": "16:00"}, *base[1:]]) == 422  # se superpone con la tarde
    assert put([{**base[0], "start": "25:00"}]) == 422
    assert put([{**base[0], "end": "07:00"}]) == 422
    assert put([]) == 422
    assert put(base[:2]) == 200  # con hueco: a la noche atiende una persona


# ---------- reglas ----------


@pytest.mark.parametrize("text,expected", [
    ("hola me pasas alias", bot_rules.PIDE_ALIAS),
    ("ALIAS", bot_rules.PIDE_ALIAS),
    ("me pasás el alías?", bot_rules.PIDE_ALIAS),
    ("pasame aliaz porfa", bot_rules.PIDE_ALIAS),
    ("me das el CBU", bot_rules.PIDE_ALIAS),
    ("cvu?", bot_rules.PIDE_ALIAS),
    ("a qué cuenta te transfiero", bot_rules.PIDE_ALIAS),
    ("adónde te pago?", bot_rules.PIDE_ALIAS),
    ("me pasás?", bot_rules.PIDE_ALIAS),
    ("cuando me pases el alias te mando el comprobante", bot_rules.PIDE_ALIAS),
    ("todavía no transferí, me pasás el alias?", bot_rules.PIDE_ALIAS),
    ("ya pagué", bot_rules.COMPROBANTE),
    ("YA PAGUE", bot_rules.COMPROBANTE),
    ("transferí recién", bot_rules.COMPROBANTE),
    ("ya te mandé la plata", bot_rules.COMPROBANTE),
    ("ya transferí al alias que me pasaste", bot_rules.COMPROBANTE),
    ("ahí va el comprobante", bot_rules.COMPROBANTE),
    ("holaaaa", bot_rules.SALUDO),
    ("Buenas tardes, cómo estás?", bot_rules.SALUDO),
    ("Hola, quiero más información. Código: ABC234", bot_rules.SALUDO),
    ("gracias!!", bot_rules.CORTESIA),
    ("👍", bot_rules.CORTESIA),
    ("ya pagué y no me llegó nada", bot_rules.RECLAMO),
    ("esto es una estafa", bot_rules.RECLAMO),
    ("quiero hablar con una persona", bot_rules.RECLAMO),
    ("no transferí", None),
    ("me doy cuenta", None),
    ("pasame el link del partido", None),
    ("hola, tienen talle 40", None),
    ("asdf qwer", None),
])
def test_intent_rules(text, expected):
    assert bot_rules.classify_rules(text) == expected


def test_no_template_confirms_a_payment():
    for variants in tpl.TEMPLATES.values():
        assert len(variants) >= 3
        for t in map(bot_rules.normalize, variants):
            assert not any(w in t for w in ("pago", "acredit", "confirm", "recib", "aprob"))


# ---------- flujo ----------


def test_asks_alias_gets_greeting_then_current_alias(client, auth, bot_on):
    incoming(client, "hola me pasas alias")
    assert kinds() == ["saludo", "alias"]
    run = Runner()
    asyncio.run(run._drain())
    assert run.waha.calls == []  # todavía no pasó la demora

    run.advance()
    with SessionLocal() as db:
        shift = current_shift(db, run.clock.now)
    assert [c[0] for c in run.waha.calls] == ["seen", "typing", "stop", "text", "typing", "stop", "text"]
    greeting, alias = run.waha.texts
    assert greeting in tpl.TEMPLATES["saludo"] and shift.alias in alias

    c = conv(client, auth)
    assert (c["alias_sent"], c["alias_shift"]) == (shift.alias, shift.name) and c["alias_sent_at"]
    assert c["needs_human"] is False and c["bot_active"] is True
    msgs = client.get(f"/conversations/{c['id']}/messages", headers=auth).json()
    assert [(m["direction"], m["is_bot"]) for m in msgs] == [("in", False), ("out", True), ("out", True)]
    assert [e["type"] for e in run.events] == ["message", "message"]


def test_delays_are_human(client, bot_on):
    before = utcnow()
    incoming(client, "alias", chat="5491100000001@c.us")
    first = queue()[0]
    # primero la espera de la ráfaga (10 s) y después la demora humana
    assert 11 + 8 <= (bot.as_utc(first.not_before) - before).total_seconds() <= 11 + 46
    incoming(client, "alias", chat="5491100000002@c.us")
    delay = (bot.as_utc(queue()[2].not_before) - bot.as_utc(queue()[2].created_at)).total_seconds()
    assert 8 + 2 * 4 <= delay <= 45 + 2 * 6  # dos mensajes ya esperaban

    rng = random.Random(1)
    assert typing_seconds("ok", rng) == 1.5
    assert typing_seconds("x" * 1000, rng) == 12
    assert all(40 / 8 <= typing_seconds("x" * 40, rng) <= 40 / 5 for _ in range(50))
    run = Runner()
    run.advance()
    assert any(2 <= s <= 6 for s in run.slept)


def test_two_misses_in_a_row_hand_off(client, auth, bot_on):
    incoming(client, "asdf qwer")
    c = conv(client, auth)
    assert kinds() == ["no_entendi"] and c["bot_active"] and not c["needs_human"]
    incoming(client, "zxcv bnm")
    c = conv(client, auth)
    assert c["bot_active"] is False and c["needs_human"] is True
    assert kinds() == []  # lo que faltaba mandar se cancela
    incoming(client, "alias")  # apagado: ya no contesta
    assert kinds() == []


def test_understood_message_resets_misses(client, auth, bot_on):
    for text_ in ("asdf qwer", "alias", "zxcv bnm"):
        incoming(client, text_)
    assert conv(client, auth)["bot_active"] is True


@pytest.mark.parametrize("text_", ["esto es una estafa", "cuánto sale el envío?"])
def test_complaint_or_other_question_goes_straight_to_a_person(client, auth, bot_on, text_):
    incoming(client, text_)
    c = conv(client, auth)
    assert c["bot_active"] is False and c["needs_human"] is True and queue() == []


@pytest.mark.parametrize("body,mime", [("", "image/jpeg"), ("", "application/pdf"), ("ya pagué", None)])
def test_receipt_flow(client, auth, bot_on, body, mime):
    incoming(client, "hola", wait=False)
    deliver_alias()
    settle()
    with SessionLocal() as db:
        db.execute(delete(BotOutbox))
        db.commit()
    events = incoming(client, body, mime=mime)
    c = conv(client, auth)
    assert c["receipt_pending"] and c["needs_human"] and c["bot_active"]
    (item,) = queue()
    delay = (bot.as_utc(item.not_before) - bot.as_utc(item.created_at)).total_seconds()
    assert item.kind == "revisar" and 20 <= delay <= 90
    assert [(e["type"], e.get("reason")) for e in events if e["type"] == "attention"] == [("attention", "receipt")]

    incoming(client, "", mime="image/jpeg")  # otra foto del mismo pago: no repite
    incoming(client, "avisame cuando esté eso")  # mientras espera, no molesta ni se apaga
    assert kinds() == ["revisar"] and conv(client, auth)["bot_active"]
    ids = [x["id"] for x in client.get("/conversations?needs_attention=true", headers=auth).json()]
    assert ids == [c["id"]]


def receipt(client):
    """Alias entregado y comprobante recibido."""
    incoming(client, "", mime="image/jpeg", wait=False)
    deliver_alias()
    settle()


def test_stickers_are_not_receipts(client, auth, bot_on):
    incoming(client, "", mime="image/webp")
    assert not conv(client, auth)["receipt_pending"] and queue() == []


def test_sale_sends_done_and_resets(client, auth, bot_on):
    receipt(client)
    run = Runner()
    run.advance()
    c = conv(client, auth)
    r = client.post(f"/conversations/{c['id']}/sale", json={"value": None}, headers=auth).json()
    assert not r["receipt_pending"] and not r["needs_human"] and r["bot_active"]
    assert kinds() == ["listo"]
    run.clock.now = utcnow()
    run.advance()
    assert run.waha.texts[-1] in tpl.TEMPLATES["listo"]


def test_drag_to_won_sends_done_once(client, auth, bot_on):
    receipt(client)
    c = conv(client, auth)
    won = next(s for s in client.get("/stages", headers=auth).json() if s["is_won"])
    client.patch(f"/conversations/{c['id']}", json={"stage_id": won["id"]}, headers=auth)
    client.post(f"/conversations/{c['id']}/sale", json={"value": 10}, headers=auth)
    assert kinds() == ["listo"]


def test_done_can_be_disabled(client, auth, bot_on):
    client.patch("/bot", json={"send_done": False}, headers=auth)
    incoming(client, "hola")
    c = conv(client, auth)
    client.post(f"/conversations/{c['id']}/sale", json={}, headers=auth)
    assert "listo" not in kinds()


def test_done_is_not_sent_if_an_operator_took_over(client, auth, bot_on):
    incoming(client, "hola")
    outgoing(client, "te atiendo yo")
    c = conv(client, auth)
    client.post(f"/conversations/{c['id']}/sale", json={}, headers=auth)
    assert kinds() == [] and conv(client, auth)["bot_active"] is False


# ---------- operador ----------


def test_operator_from_panel_cancels_pending(client, auth, bot_on, fake_provider):
    incoming(client, "alias")
    c = conv(client, auth)
    r = client.post(f"/conversations/{c['id']}/messages", json={"text": "hola, soy Ana"}, headers=auth)
    assert r.status_code == 201 and r.json()["is_bot"] is False
    assert kinds() == [] and len(queue("cancelled")) == 2
    assert conv(client, auth)["bot_active"] is False
    run = Runner()
    run.advance()
    assert run.waha.calls == []

    r = client.post(f"/conversations/{c['id']}/bot/reactivate", headers=auth).json()
    assert r["bot_active"] is True
    incoming(client, "alias")
    assert "alias" in kinds()


def test_operator_from_phone_cancels_pending(client, auth, bot_on):
    incoming(client, "alias")
    outgoing(client, "hola, te atiendo")
    assert kinds() == [] and conv(client, auth)["bot_active"] is False


def test_operator_writing_while_bot_types_stops_the_send(client, auth, bot_on):
    incoming(client, "alias")
    run = Runner()
    run.on_sleep = lambda _: outgoing(client, "esperá que te paso yo") if not queue("cancelled") else None
    run.advance()
    assert run.waha.texts == [] and run.waha.calls[-1][0] == "stop"


def test_own_echo_is_not_an_operator(client, auth, bot_on):
    """WAHA avisa del mensaje del bot antes de que el worker lo guarde."""
    incoming(client, "alias")
    run = Runner()
    run.waha.on_send = lambda chat, body, message_id: outgoing(client, body, chat, message_id)
    run.advance()
    c = conv(client, auth)
    assert len(run.waha.texts) == 2 and c["bot_active"] is True
    msgs = client.get(f"/conversations/{c['id']}/messages", headers=auth).json()
    assert [m["is_bot"] for m in msgs] == [False, True, True]


# ---------- worker ----------


def test_worker_respects_max_concurrent(client, bot_on):
    for i in range(7):
        incoming(client, "alias", chat=f"54911000000{i:02}@c.us")
    run = Runner(limit=3)
    seen = []
    run.on_sleep = lambda _: seen.append(len(run.worker.active))
    run.advance()
    assert max(seen) == 3
    assert len(run.waha.texts) == 14 and kinds() == []
    # dentro de cada chat, primero el saludo y después el alias
    for i in range(7):
        texts = [t for n, chat, t in run.waha.calls if n == "text" and chat == f"54911000000{i:02}@c.us"]
        assert texts[0] in tpl.TEMPLATES["saludo"] and "sol." in texts[1]


def test_missing_waha_endpoints_do_not_block_sending(client, bot_on):
    incoming(client, "hola")
    run = Runner()
    run.waha.missing = {"seen", "typing", "stop"}
    run.advance()
    assert len(run.waha.texts) == 1
    assert run.worker.unsupported == {"send_seen", "start_typing", "stop_typing"}


def test_send_failure_asks_for_a_person(client, auth, bot_on):
    incoming(client, "alias")
    run = Runner()
    run.waha.send_error = "WAHA no responde"
    run.advance()
    c = conv(client, auth)
    assert c["needs_human"] and not c["bot_active"]
    assert [i.status for i in queue()] == ["failed", "cancelled"]
    assert run.events[-1]["type"] == "attention"


def test_disconnected_number_waits_then_expires(client, auth, bot_on):
    incoming(client, "hola")
    client.post(HOOK, json=waha_event(event="session.status", status="FAILED"))
    run = Runner()
    run.advance(120)
    assert kinds() == ["saludo"] and run.waha.calls == []
    run.advance(3600)
    assert kinds() == [] and conv(client, auth)["needs_human"]


def test_queue_survives_restart(client, auth, bot_on):
    incoming(client, "alias")
    with SessionLocal() as db:
        db.scalars(select(BotOutbox).order_by(BotOutbox.id)).first().status = "typing"  # se cortó escribiendo
        db.commit()
    run = Runner()
    run.worker._recover()
    run.advance()
    assert len(run.waha.texts) == 2


def test_interrupted_send_is_not_repeated(client, auth, bot_on):
    incoming(client, "hola")
    with SessionLocal() as db:
        item = db.scalar(select(BotOutbox))
        item.status, item.body = "sending", "Hola! Cómo va?"
        db.commit()
    run = Runner()
    run.worker._recover()
    run.advance()
    assert run.waha.texts == [] and conv(client, auth)["needs_human"]


def test_serve_loop_sends_and_stops(client, bot_on):
    incoming(client, "hola")
    run = Runner()

    async def scenario():
        task = asyncio.create_task(run.worker.serve())
        for _ in range(500):
            await asyncio.sleep(0)
            if run.waha.texts:
                break
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    assert len(run.waha.texts) == 1


def test_turning_the_bot_off_cancels_what_was_waiting(client, auth, bot_on):
    incoming(client, "alias")
    client.patch("/bot", json={"enabled": False}, headers=auth)
    run = Runner()
    run.advance()
    assert run.waha.calls == [] and len(queue("cancelled")) == 2


def test_variant_is_not_repeated(client, bot_on):
    with SessionLocal() as db:
        incoming(client, "hola")
        c = db.scalar(select(Conversation))
        last = queue()[0].variant
        for _ in range(30):
            bot.enqueue(db, c, ["saludo"], now=utcnow(), rng=random.Random())
            variant = db.scalar(select(BotOutbox.variant).order_by(BotOutbox.id.desc()).limit(1))
            assert variant != last
            last = variant


# ---------- a quién no contesta ----------


def test_groups_status_and_own_messages_ignored(client, auth, bot_on):
    incoming(client, "alias", chat="123@g.us")
    incoming(client, "alias", chat="status@broadcast")
    incoming(client, "alias", chat="999@newsletter")
    outgoing(client, "alias", chat="5491100000009@c.us")
    assert queue() == []


def test_off_by_default_and_per_number(client, auth, number):
    client.post(HOOK, json=waha_event(event="session.status", status="WORKING"))
    assert number["bot_enabled"] is False and client.get("/bot", headers=auth).json()["enabled"] is False
    incoming(client, "alias")
    client.patch("/bot", json={"enabled": True}, headers=auth)
    incoming(client, "alias")
    assert queue() == []


def test_old_messages_are_not_answered(client, bot_on):
    incoming(client, "alias", ts=1_700_000_000)
    assert queue() == []


def test_missing_alias_goes_to_a_person(client, auth, bot_on):
    save_aliases(client, auth, ("", "", ""))
    incoming(client, "alias")
    assert queue() == [] and conv(client, auth)["needs_human"]


def test_conversations_from_before_the_bot_stay_off():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        for table in ("whatsapp_numbers", "conversations", "messages"):
            conn.execute(text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))
            conn.execute(text(f"INSERT INTO {table} (id) VALUES (1)"))
    add_missing_columns(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT bot_active, needs_human, alias_sent FROM conversations")).one() == (0, 0, None)
        assert conn.execute(text("SELECT is_bot FROM messages")).scalar() == 0


# ---------- clasificador con IA ----------


class FakeClaude:
    def __init__(self, output=None, error=None, stop_reason="end_turn"):
        self.output, self.error, self.stop_reason, self.requests = output, error, stop_reason, []
        self.messages = self

    def create(self, **request):
        self.requests.append(request)
        if self.error:
            raise self.error
        blocks = [SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=self.output)]
        return SimpleNamespace(
            stop_reason=self.stop_reason, content=blocks,
            usage=SimpleNamespace(input_tokens=100, cache_read_input_tokens=20, cache_creation_input_tokens=None, output_tokens=9),
        )


@pytest.fixture()
def claude(monkeypatch):
    def install(**kwargs):
        fake = FakeClaude(**kwargs)
        monkeypatch.setattr(get_settings(), "anthropic_api_key", "clave-de-prueba")
        monkeypatch.setattr(bot_ai_client, "_anthropic", lambda key, timeout: fake)
        return fake

    return install


@pytest.mark.parametrize("label", bot_ai.LABELS)
def test_ai_valid_labels(client, claude, label):
    faq_id = 7 if label == bot_rules.FAQ else None
    fake = claude(output=json.dumps({"intencion": label, "faq_id": faq_id, "confianza": 0.9}))
    result = bot_ai.classify(["x" * 2000], faqs=[bot_ai.AiFaq(7, "Horarios")])
    assert (result.intent, result.faq_id, result.answered) == (label, faq_id, True)
    request = fake.requests[0]
    assert request["model"] == "claude-haiku-5-5"
    assert json.loads(request["messages"][0]["content"]) == {
        "mensajes": {"anteriores": [], "nuevos": ["x" * 500]}, "alias_ya_entregado": False}


@pytest.mark.parametrize("kwargs", [
    {"output": '{"intencion": "confirmar_pago", "faq_id": null, "confianza": 1}'},
    {"output": '{"intencion": "faq", "faq_id": 99, "confianza": 0.95}'},
    {"output": '{"intencion": "faq", "faq_id": null, "confianza": 0.95}'},
    {"output": '{"intencion": "pide_alias", "faq_id": 7, "confianza": 0.95}'},
    {"output": '{"intencion": "pide_alias", "faq_id": null, "confianza": 0.59}'},
    {"output": '{"intencion": "pide_alias", "faq_id": null, "confianza": 7}'},
    {"output": '{"intencion": "pide_alias", "faq_id": null, "confianza": NaN}'},
    {"output": '{"intencion": "pide_alias", "faq_id": null, "confianza": true}'},
    {"output": '{"intencion": "pide_alias", "faq_id": null}'},
    {"output": "pide_alias"},
    {"output": '["pide_alias"]'},
    {"output": ""},
    {"output": '{"intencion": "pide_alias", "faq_id": null, "confianza": 1}', "stop_reason": "max_tokens"},
    {"error": TimeoutError("tardó más de 8 s")},
])
def test_ai_invalid_output_is_otra_cosa(client, claude, caplog, kwargs):
    claude(**kwargs)
    result = bot_ai.classify(["texto privado"], faqs=[bot_ai.AiFaq(7, "Horarios")])
    assert (result.intent, result.faq_id) == (bot_rules.OTRA_COSA, None)
    assert "clave-de-prueba" not in caplog.text and "texto privado" not in caplog.text


def test_ai_not_called_without_key(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "")
    monkeypatch.setattr(bot_ai_client, "_anthropic", lambda *_: pytest.fail("no debería llamar a la IA"))
    result = bot_ai.classify(["algo raro"])
    assert result.intent == bot_rules.OTRA_COSA and result.answered is False


def test_ai_only_when_rules_do_not_match(client, auth, bot_on, monkeypatch):
    asked = []
    reply = bot_ai.AiResult(bot_rules.PIDE_ALIAS, None, 0.9, answered=True)
    monkeypatch.setattr(bot_ai, "classify", lambda new, **_: asked.extend(new) or reply)
    incoming(client, "alias")
    assert asked == []
    incoming(client, "mandame eso para girarte", chat="5491100000003@c.us")
    assert asked == ["mandame eso para girarte"] and kinds().count("alias") == 2


# ---------- panel ----------


def test_bot_panel_is_admin_only(client, auth, bot_on):
    incoming(client, "alias")
    data = client.get("/bot", headers=auth).json()
    assert data["max_concurrent"] == 3 and data["ai"]["status"] == "sin_clave"
    assert [q["kind"] for q in data["queue"]] == ["saludo", "alias"]
    assert "anthropic" not in json.dumps(data).lower()

    with SessionLocal() as db:
        db.add(User(email="op@test.com", name="Op", hashed_password=hash_password("op-pass"), role="operator"))
        db.commit()
    token = client.post("/auth/login", data={"username": "op@test.com", "password": "op-pass"}).json()["access_token"]
    op = {"Authorization": f"Bearer {token}"}
    assert client.get("/bot", headers=op).status_code == 403
    assert client.patch("/bot", json={"enabled": False}, headers=op).status_code == 403
    assert client.put("/bot/shifts", json=data["shifts"], headers=op).status_code == 403


def test_attended_clears_flags(client, auth, bot_on):
    receipt(client)
    c = conv(client, auth)
    r = client.post(f"/conversations/{c['id']}/attended", headers=auth).json()
    assert not r["receipt_pending"] and not r["needs_human"]
