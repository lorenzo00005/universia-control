"""Con el bot apagado no sale ni se marca nada; el modo aprendizaje sigue observando."""
import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import BotDecision, BotOutbox, BotShadowLog, Conversation, utcnow
from app.services import bot, bot_ai
from tests.test_bot import Runner, bot_on, conv, incoming, save_aliases  # noqa: F401
from tests.test_bot_learning import shadow


def switch_off(client, auth, number, which):
    if which == "general":
        client.patch("/bot", json={"enabled": False}, headers=auth)
    else:
        client.patch(f"/numbers/{number['id']}", json={"bot_enabled": False}, headers=auth)


def leave_in_queue(status):
    """Un mensaje que quedó en la cola de cuando el bot estaba encendido."""
    with SessionLocal() as db:
        c = db.scalar(select(Conversation))
        c.bot_active = True
        db.add(BotOutbox(conversation_id=c.id, kind="saludo", status=status, body="Hola", not_before=utcnow()))
        db.commit()
        return c.id


def assert_untouched(client, auth, run):
    c = conv(client, auth)
    assert not c["needs_human"] and not c["receipt_pending"] and c["alias_sent"] is None
    assert run.waha.calls == [] and run.events == []


def test_off_by_default(client, auth, number):
    assert client.get("/bot", headers=auth).json()["enabled"] is False and number["bot_enabled"] is False
    assert client.get("/bot/learning", headers=auth).json()["enabled"] is True and number["learning_enabled"] is True


@pytest.mark.parametrize("which", ["general", "numero"])
def test_nothing_goes_out_while_off_but_learning_observes(client, auth, bot_on, number, monkeypatch, which):  # noqa: F811
    monkeypatch.setattr(bot_ai, "classify", lambda new, **_: bot_ai.AiResult())
    switch_off(client, auth, number, which)
    incoming(client, "me pasas el alias")
    incoming(client, "", mime="image/jpeg")
    incoming(client, "esto es una estafa")
    client.post(f"/conversations/{conv(client, auth)['id']}/sale", json={"value": 100}, headers=auth)
    run = Runner()
    run.advance()
    assert_untouched(client, auth, run)
    assert shadow() >= 1
    with SessionLocal() as db:
        assert db.scalars(select(BotOutbox)).all() == [] and db.scalars(select(BotDecision)).all() == []
        assert db.scalars(select(BotShadowLog)).all()


@pytest.mark.parametrize("which", ["general", "numero"])
@pytest.mark.parametrize("status", ["pending", "typing", "sending"])
def test_leftover_queue_is_dropped_after_a_restart(client, auth, bot_on, number, which, status):  # noqa: F811
    switch_off(client, auth, number, which)
    incoming(client, "hola")
    leave_in_queue(status)
    run = Runner()
    run.events += run.worker._recover()
    run.advance()
    assert_untouched(client, auth, run)
    with SessionLocal() as db:
        assert db.scalar(select(BotOutbox.status)) == ("failed" if status == "sending" else "cancelled")


def test_failed_analysis_does_not_flag_when_off(client, auth, bot_on, number):  # noqa: F811
    incoming(client, "hola", wait=False)
    switch_off(client, auth, number, "general")
    assert bot.give_up_burst(conv(client, auth)["id"]) == []
    assert_untouched(client, auth, Runner())
    with SessionLocal() as db:
        assert db.scalar(select(Conversation)).bot_due_at is None


@pytest.mark.parametrize("which", ["general", "numero"])
def test_switching_off_while_typing_sends_nothing(client, auth, bot_on, number, which):  # noqa: F811
    incoming(client, "me pasas el alias")
    run = Runner()
    run.on_sleep = lambda _: switch_off(client, auth, number, which)
    run.advance()
    assert run.waha.texts == [] and not conv(client, auth)["needs_human"]
    run.on_sleep = None
    run.advance()
    assert run.waha.texts == []


def test_off_with_every_kind_of_message(client, auth, bot_on, number):  # noqa: F811
    switch_off(client, auth, number, "general")
    messages = [("hola", {}), ("ya pague", {}), ("quiero hablar con alguien", {}), ("asdf", {}), ("qwer", {}), ("", {"mime": "application/pdf"}),
                ("", {"mime": "audio/ogg"}), ("", {"mime": "image/webp"})]
    for i, (body, extra) in enumerate(messages):
        incoming(client, body, chat=f"549110000010{i}@c.us", **extra)
    run = Runner()
    run.advance()
    run.advance(3600)
    assert run.waha.calls == [] and run.events == []
    for c in client.get("/conversations", headers=auth).json():
        assert not c["needs_human"] and not c["receipt_pending"] and c["alias_sent"] is None
