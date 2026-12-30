"""Proveedor de IA configurable, sanitización, errores, consumo y modo aprendizaje sin IA. Todo sin red."""
import json
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.models import BotAiUsage, BotShadowLog, BotSuggestion, Contact, utcnow
from app.services import bot_ai, bot_ai_client, bot_learning, bot_rules, bot_suggestions, bot_templates as tpl
from app.services.bot_privacy import has_masked_data, sanitize
from tests.test_bot import Clock, bot_on, claude, conv, incoming, kinds, queue, save_aliases  # noqa: F401
from tests.test_bot_learning import chat, learn, shadow

KEY = "sk-clave-secreta-de-prueba"
CBU = "0000003100010000000001"


def answer(intent="saludo", confidence=0.9, faq_id=None):
    return json.dumps({"intencion": intent, "faq_id": faq_id, "confianza": confidence})


class FakeDeepSeek:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.status, self.content, self.finish, self.error, self.raw = 200, answer(), "stop", None, None

    def __call__(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": f"detalle con {KEY}"}})
        if self.raw is not None:
            return httpx.Response(200, content=self.raw)
        return httpx.Response(200, json={
            "choices": [{"finish_reason": self.finish, "message": {"role": "assistant", "content": self.content}}],
            "usage": {"prompt_tokens": 300, "completion_tokens": 15, "total_tokens": 315},
        })

    def body(self, index=-1):
        return json.loads(self.requests[index].content)

    def sent(self, index=-1):
        return json.loads(self.body(index)["messages"][1]["content"])


@pytest.fixture()
def deepseek(client, monkeypatch):
    fake = FakeDeepSeek()
    monkeypatch.setattr(get_settings(), "deepseek_api_key", KEY)
    monkeypatch.setattr(bot_ai_client, "_http_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(fake), timeout=timeout))
    return fake


@pytest.fixture()
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(bot_ai_client.breaker, "clock", fake)
    return fake


@pytest.fixture()
def real_ai(bot_on, monkeypatch):  # noqa: F811
    """`bot_on` reemplaza la clasificación: acá se usa la de verdad."""
    monkeypatch.setattr(bot_ai, "classify", CLASSIFY)
    return bot_on


CLASSIFY = bot_ai.classify


def ai_state(client, auth):
    return client.get("/bot", headers=auth).json()["ai"]


# ---------- selección de proveedor ----------


@pytest.mark.parametrize("chosen,anthropic,deepseek_key,expected,ready", [
    ("", "a", "d", "anthropic", True), ("", "", "d", "deepseek", True), ("", "", "", "none", False), ("", " ", " ", "none", False),
    ("deepseek", "a", "d", "deepseek", True), ("DeepSeek ", "a", "d", "deepseek", True), ("anthropic", "a", "d", "anthropic", True),
    ("none", "a", "d", "none", False), ("deepseek", "a", "", "deepseek", False), ("anthropic", "", "d", "anthropic", False),
    ("otro", "a", "d", "none", False),
])
def test_provider_selection(monkeypatch, chosen, anthropic, deepseek_key, expected, ready):
    for name, value in (("bot_ai_provider", chosen), ("anthropic_api_key", anthropic), ("deepseek_api_key", deepseek_key)):
        monkeypatch.setattr(get_settings(), name, value)
    provider = bot_ai_client.current()
    assert (provider.name, provider.ready, bot_ai.enabled()) == (expected, ready, ready)


def test_empty_variables_use_the_defaults(monkeypatch):
    settings = Settings(_env_file=None)  # conftest las deja definidas y vacías
    assert settings.bot_learning_use_ai is True
    monkeypatch.setattr(get_settings(), "bot_ai_provider", "deepseek")
    provider = bot_ai_client.current()
    assert (provider.model, provider.base_url) == ("deepseek-flash", "https://api.deepseek.com")
    monkeypatch.setattr(get_settings(), "deepseek_model", "otro-modelo")
    monkeypatch.setattr(get_settings(), "deepseek_base_url", "https://proxy.example/v1/")
    provider = bot_ai_client.current()
    assert (provider.model, provider.base_url) == ("otro-modelo", "https://proxy.example/v1")
    monkeypatch.setenv("BOT_LEARNING_USE_AI", "false")
    assert Settings(_env_file=None).bot_learning_use_ai is False


def test_deepseek_request(deepseek):
    result = bot_ai.classify(["algo raro"], instructions="Vendemos fichas.")
    assert (result.intent, result.answered, result.confidence) == ("saludo", True, 0.9)
    assert result.call == bot_ai_client.AiCall("deepseek", "deepseek-flash", 300, 15)
    request, body = deepseek.requests[0], deepseek.body()
    assert str(request.url) == "https://api.deepseek.com/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert (body["model"], body["response_format"], body["thinking"]) == ("deepseek-flash", {"type": "json_object"}, {"type": "disabled"})
    assert "json" in body["messages"][0]["content"] and "Vendemos fichas." in body["messages"][0]["content"]
    assert deepseek.sent() == {"mensajes": {"anteriores": [], "nuevos": ["algo raro"]}, "alias_ya_entregado": False}


# ---------- sin IA ----------


@pytest.mark.parametrize("provider,keys,status", [
    ("none", "a", "apagada"), ("", "", "sin_clave"), ("deepseek", "", "sin_clave"), ("anthropic", "", "sin_clave"),
])
def test_without_ai_the_bot_keeps_working(client, auth, real_ai, monkeypatch, caplog, provider, keys, status):
    for name, value in (("bot_ai_provider", provider), ("anthropic_api_key", keys), ("deepseek_api_key", keys)):
        monkeypatch.setattr(get_settings(), name, value)
    monkeypatch.setattr(bot_ai_client, "complete", lambda *_, **__: pytest.fail("no debería llamar a la IA"))
    incoming(client, "alias")
    assert kinds() == ["saludo", "alias"]
    other = "5491100000003@c.us"
    incoming(client, "tirame la goma", chat=other)
    assert kinds()[2:] == ["no_entendi"]
    incoming(client, "asdf qwer", chat=other)  # segundo que no entiende: sigue una persona
    needs = {c["contact"]["chat_id"]: c["needs_human"] for c in client.get("/conversations", headers=auth).json()}
    assert needs[other] is True
    state = ai_state(client, auth)
    assert (state["status"], state["error"], state["calls_today"]) == (status, None, 0)
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]


# ---------- validación de la salida ----------


@pytest.mark.parametrize("content,intent,answered", [
    (answer("pide_alias", 0.6), "pide_alias", True),
    (answer("pide_alias", 0.59), "otra_cosa", True),
    (answer("mandar_alias"), "otra_cosa", False),
    (answer("faq", faq_id=99), "otra_cosa", False),
    ('{"intencion": "pide_alias", "faq_id": null, "confianza": 1, "respuesta": "tomá el alias"}', "otra_cosa", False),
    ("   ", "otra_cosa", False), ("", "otra_cosa", False), (None, "otra_cosa", False), ("no es json", "otra_cosa", False),
])
def test_deepseek_output_is_validated(client, auth, deepseek, content, intent, answered):
    deepseek.content = content
    result = bot_ai.classify(["algo raro"])
    assert (result.intent, result.answered) == (intent, answered)
    assert len(deepseek.requests) == 1 and result.call.tokens_in == 300  # sin reintentos, y lo gastado se anota igual
    state = ai_state(client, auth)
    assert (state["status"], state["tokens_in_today"], state["tokens_out_today"]) == ("activa", 300, 15)


def test_cut_answer_is_rejected(deepseek):
    deepseek.finish = "length"
    assert bot_ai.classify(["algo raro"]).answered is False


def test_ai_text_never_reaches_the_customer(client, auth, real_ai, deepseek):
    deepseek.content = '{"intencion": "saludo", "faq_id": null, "confianza": 0.9, "texto": "TEXTO DE LA IA"}'
    incoming(client, "tirame la goma")
    assert kinds() == ["no_entendi"] and "TEXTO DE LA IA" not in json.dumps(tpl.TEMPLATES)


# ---------- sanitización ----------


ALIASES = ("sol.manana", "TiendaLuna")


@pytest.mark.parametrize("text,expected", [
    # teléfonos, con y sin +54
    ("mi cel es +54 9 11 5555-4444", "mi cel es <TEL>"),
    ("+5491155554444", "<TEL>"),
    ("5491155554444 escribime", "<TEL> escribime"),
    ("llamame al 11 5555 4444 dale", "llamame al <TEL> dale"),
    ("(011) 15-5555-4444", "<TEL>"),
    ("0341 155 123456", "<TEL>"),
    ("1155554444", "<TEL>"),
    ("4555-1234", "<TEL>"),
    # CBU, CVU, DNI, CUIT, tarjetas
    (f"cbu {CBU}", "cbu <NUM>"),
    ("00000031 00010000000001", "<NUM>"),
    ("0000003-1-0001000000000-1", "<NUM>"),
    (f"cbu{CBU}ok", "<ALIAS>"),
    ("dni 30.123.456", "dni <NUM>"),
    ("dni 30123456", "dni <NUM>"),
    ("cuit 20-30123456-7", "cuit <NUM>"),
    ("tarjeta 4509 9535 6623 3704", "tarjeta <NUM>"),
    # mails y links
    ("ana.perez+x@mail.com.ar gracias", "<EMAIL> gracias"),
    ("es ana @ gmail.com", "es <EMAIL>"),
    ("ana@gmail", "<EMAIL>"),
    ("mirá https://mp.com/x?id=1 y www.sitio.com", "mirá <URL> y <URL>"),
    ("wa.me/5491155554444", "<URL>"),
    ("entrá a casino.com.ar/promo", "entrá a <URL>"),
    # alias: de los turnos y con forma de alias
    ("te mandé a sol.manana", "te mandé a <ALIAS>"),
    ("te mandé a SOL MAÑANA", "te mandé a <ALIAS>"),
    ("era tiendaluna no?", "era <ALIAS> no?"),
    ("perro.gato.casa", "<ALIAS>"),
    ("mandé a juan.mp.", "mandé a <ALIAS>."),
    ("juan-perez.uala", "<ALIAS>"),
    ("lo mandé a juanperez22", "lo mandé a <ALIAS>"),
    ("mi alias es pepito", "mi alias es <ALIAS>"),
    ("alias: TIENDASOL", "alias: <ALIAS>"),
    ("perro . gato . casa", "<ALIAS>"),
    ("soy @pepito.ok", "soy <ALIAS>"),
    ("contraseña: hola123", "contraseña: <CLAVE>"),
    # nombre del contacto, con y sin acentos
    ("soy josé pérez", "soy <NOMBRE> <NOMBRE>"),
    ("Soy JOSE", "Soy <NOMBRE>"),
    # lo que hace falta para entender el mensaje queda igual
    ("hola, me pasás el alias?", "hola, me pasás el alias?"),
    ("quiero cargar 5000 pesos", "quiero cargar 5000 pesos"),
    ("cargo 10.000 o 20mil?", "cargo 10.000 o 20mil?"),
    ("c.b.u. porfa", "c.b.u. porfa"),
    ("abren a las 9:30 o 10hs...no sé", "abren a las 9:30 o 10hs...no sé"),
])
def test_sanitize(text, expected):
    assert sanitize(text, ALIASES, "José Pérez 🙏") == expected


def test_sanitize_edge_cases():
    assert sanitize("11\u200b5555\u200b4444") == "<TEL>"  # caracteres invisibles
    assert sanitize("１１５５５５４４４４") == "<TEL>"
    assert sanitize("me pasas el alias", names="Alias") == "me pasas el alias"  # un nombre no arruina el pedido
    assert sanitize("+54 9 11 5555-4444 soy Tel", names="Tel") == "<TEL> soy <NOMBRE>"  # sin tocar las marcas
    assert sanitize("", ALIASES, "x") == "" and sanitize("hola", ("", "..."), None) == "hola"
    assert sanitize(sanitize("a perro.gato.casa 1155554444")) == "a <ALIAS> <TEL>"
    assert has_masked_data("Escribí al <TEL>") and has_masked_data("Hola <NOMBRE>") and not has_masked_data("a < b")


def test_only_clean_text_leaves_the_server(client, auth, real_ai, deepseek):
    """De punta a punta: ni nombre, ni número, ni alias, ni epígrafes, en ninguna parte del pedido."""
    client.put("/bot/instructions", json={"text": "Nuestro alias es sol.manana y el tel 1144443333."}, headers=auth)
    client.post("/bot/faqs", json={"title": "Envíos", "examples": ["mandan a perro.gato.casa"], "answer": "RESPUESTA"}, headers=auth)
    incoming(client, f"soy Ramona Quiroga, {CBU}")
    with SessionLocal() as db:
        contact = db.scalar(select(Contact))
        contact.name = "Ramona Quiroga"
        db.commit()
    incoming(client, "epigrafe-secreto.pdf", mime="application/pdf")
    deepseek.requests.clear()
    result = bot_ai.classify(
        ["y" * 490 + f" {CBU}", "ramona, tirame la goma +54 9 341 555-1234"], previous=["mensaje-de-antes"], aliases=("sol.manana",), contact_name=contact.name,
    )
    assert result.answered
    raw = deepseek.requests[0].content.decode()
    assert deepseek.sent()["mensajes"]["nuevos"] == ["y" * 490 + " <NUM>", "<NOMBRE>, tirame la goma <TEL>"]
    for secret in ("amona", "Quiroga", "sol.manana", "1144443333", "perro.gato", "RESPUESTA", "00000", "555-1234", contact.chat_id, "mensaje-de-antes", KEY):
        assert secret not in raw


def test_the_bot_sends_the_contact_name_masked(client, auth, real_ai, deepseek):
    incoming(client, "hola")
    with SessionLocal() as db:
        db.scalar(select(Contact)).name = "Ramona Quiroga"
        db.commit()
    incoming(client, "ramona te habla, mandé a sol.manana")
    assert deepseek.sent()["mensajes"] == {"anteriores": ["hola"], "nuevos": ["<NOMBRE> te habla, mandé a <ALIAS>"]}


def test_receipts_never_use_ai(client, auth, real_ai, deepseek):
    incoming(client, "", mime="image/jpeg")
    incoming(client, "comprobante_ramona.pdf", mime="application/pdf", chat="5491100000003@c.us")
    assert deepseek.requests == []


def test_caption_of_a_receipt_is_not_context(client, auth, real_ai, deepseek):
    from app.models import Conversation

    incoming(client, "comprobante_ramona.pdf", mime="application/pdf")
    with SessionLocal() as db:
        c = db.scalar(select(Conversation))
        c.bot_active, c.needs_human = True, False
        db.commit()
    incoming(client, "tirame la goma")
    assert deepseek.sent()["mensajes"] == {"anteriores": [], "nuevos": ["tirame la goma"]}


def test_log_has_the_clean_text_only_for_the_try_box(client, auth, real_ai, deepseek, caplog):
    caplog.set_level("INFO", logger="uvicorn.error")
    client.post("/bot/test", json={"messages": ["tirame la goma 1155554444"]}, headers=auth)
    assert "tirame la goma <TEL>" in caplog.text and "1155554444" not in caplog.text
    caplog.clear()
    incoming(client, "algo que escribio un cliente")
    assert len(deepseek.requests) == 2 and "escribio" not in caplog.text


# ---------- errores ----------


@pytest.mark.parametrize("status,reason", [
    (402, "saldo insuficiente"), (401, "rechazó la clave"), (403, "rechazó la clave"), (429, "demasiados pedidos"), (500, "HTTP 500"),
])
def test_http_errors_pause_the_ai(client, auth, deepseek, clock, caplog, status, reason):
    deepseek.status = status
    result = bot_ai.classify(["texto privado"])
    assert result.intent == bot_rules.OTRA_COSA and not result.answered and reason in result.reason
    assert result.call == bot_ai_client.AiCall("deepseek", "deepseek-flash", 0, 0)
    assert bot_ai.classify(["otro"]).call is None and len(deepseek.requests) == 1  # en pausa: no insiste
    state = ai_state(client, auth)
    assert state["status"] == "error" and reason in state["error"] and state["retry_at"]
    assert reason in client.get("/bot/learning/pending", headers=auth).json()["ai_error"]
    assert KEY not in caplog.text and "texto privado" not in caplog.text and KEY not in json.dumps(state)


@pytest.mark.parametrize("error,reason", [
    (httpx.ReadTimeout("x"), "tardó demasiado"), (httpx.ConnectTimeout("x"), "tardó demasiado"), (httpx.ConnectError("x"), "no se pudo conectar"),
])
def test_network_errors_pause_the_ai(deepseek, error, reason):
    deepseek.error = error
    assert reason in bot_ai.classify(["x y z"]).reason
    assert bot_ai_client.status()["status"] == "error"


def test_unreadable_answer_pauses_the_ai(deepseek):
    deepseek.raw = b"<html>"
    assert "ilegible" in bot_ai.classify(["x y z"]).reason


def test_total_time_is_limited(deepseek, monkeypatch):
    """Las líneas vacías que mandan para mantener la conexión no estiran la espera."""
    times = iter([0.0, 100.0])
    monkeypatch.setattr(bot_ai_client, "time", SimpleNamespace(monotonic=lambda: next(times)))
    assert "tardó demasiado" in bot_ai.classify(["x y z"]).reason


def test_backoff_grows_up_to_a_limit_and_recovers(client, auth, deepseek, clock):
    deepseek.status = 402
    pauses = []
    for _ in range(9):
        bot_ai.classify(["x y z"])
        pause = bot_ai_client.breaker.until - clock.now
        pauses.append(pause.total_seconds() / 60)
        clock.now += pause - timedelta(seconds=1)
        assert bot_ai.classify(["x y z"]).call is None
        clock.now += timedelta(seconds=1)
    assert pauses == [1, 2, 4, 8, 16, 32, 60, 60, 60] and len(deepseek.requests) == 9
    deepseek.status = 200
    assert bot_ai.classify(["x y z"]).answered and ai_state(client, auth)["status"] == "activa"
    assert client.get("/bot/learning/pending", headers=auth).json()["ai_error"] is None


def test_only_one_probe_after_a_pause_and_old_failures_do_not_count(clock):
    breaker = bot_ai_client.breaker
    started = breaker.enter(8)
    clock.now += timedelta(seconds=1)
    breaker.fail("x", started)
    breaker.fail("x", started)  # otra llamada que había salido a la vez
    assert breaker.failures == 1
    clock.now += timedelta(minutes=2)
    breaker.enter(8)
    with pytest.raises(bot_ai_client.AiUnavailable):
        breaker.enter(8)
    clock.now += timedelta(seconds=20)  # la prueba nunca volvió
    breaker.enter(8)


def test_402_does_not_stop_the_bot(client, auth, real_ai, deepseek):
    deepseek.status = 402
    incoming(client, "tirame la goma")
    assert kinds() == ["no_entendi"]
    incoming(client, "alias")
    assert kinds()[-1] == "alias"
    row = client.get("/bot/decisions", headers=auth).json()[1]
    assert (row["source"], row["ai_provider"], row["ai_model"], row["ai_tokens_in"]) == ("nada", "deepseek", "deepseek-flash", 0)
    assert "saldo insuficiente" in row["reason"]


@pytest.mark.parametrize("code,detail,reason", [
    (402, "", "saldo insuficiente"), (400, "Your credit balance is too low", "saldo insuficiente"), (401, "", "rechazó la clave"),
])
def test_anthropic_errors(client, claude, code, detail, reason):  # noqa: F811
    import anthropic

    response = httpx.Response(code, request=httpx.Request("POST", "https://x"))
    claude(error=anthropic.APIStatusError(detail, response=response, body=None))
    assert reason in bot_ai.classify(["x y z"]).reason and bot_ai_client.status()["status"] == "error"


# ---------- registro y consumo ----------


def test_decisions_and_usage(client, auth, real_ai, deepseek):
    incoming(client, "tirame la goma")
    incoming(client, "alias")
    rule, ai = client.get("/bot/decisions", headers=auth).json()
    assert (ai["ai_provider"], ai["ai_model"], ai["ai_tokens_in"], ai["ai_tokens_out"]) == ("deepseek", "deepseek-flash", 300, 15)
    assert rule["ai_provider"] is None and rule["ai_tokens_in"] is None
    client.post("/bot/test", json={"messages": ["tirame la goma"]}, headers=auth)  # "Probar" también gasta
    with SessionLocal() as db:
        db.add(BotAiUsage(day="2020-01-01", provider="deepseek", model="deepseek-flash", calls=9, tokens_in=9, tokens_out=9))
        db.commit()
    state = ai_state(client, auth)
    assert (state["calls_today"], state["tokens_in_today"], state["tokens_out_today"]) == (2, 600, 30)
    assert (state["provider"], state["model"], state["status"], state["learning"]) == ("deepseek", "deepseek-flash", "activa", True)


def test_the_key_is_never_shown(client, auth, deepseek):
    bot_ai.classify(["x y z"])
    for path in ("", "/decisions", "/learning", "/learning/pending", "/learning/improve"):
        text = client.get(f"/bot{path}", headers=auth).text
        assert KEY not in text and KEY[-4:] not in text and "sk-" not in text
    assert KEY not in repr(bot_ai_client.current())


# ---------- modo aprendizaje ----------


@pytest.fixture()
def learning(client, auth, number):
    save_aliases(client, auth)
    return number


@pytest.mark.parametrize("use_ai,source,requests", [(True, "ia", 1), (False, "nada", 0)])
def test_learning_with_and_without_ai(client, auth, learning, deepseek, monkeypatch, use_ai, source, requests):
    monkeypatch.setattr(get_settings(), "bot_learning_use_ai", use_ai)
    incoming(client, "tirame la goma, mandé a sol.manana y a 1155554444", wait=False)
    assert shadow() == 1 and len(deepseek.requests) == requests
    with SessionLocal() as db:
        assert db.scalar(select(BotShadowLog)).source == source
    if use_ai:
        assert deepseek.sent()["mensajes"]["nuevos"] == ["tirame la goma, mandé a <ALIAS> y a <TEL>"]
    assert client.get("/bot/learning", headers=auth).json()["ai_enabled"] is use_ai
    assert client.post("/bot/learning/improve", headers=auth).status_code == (202 if use_ai else 422)


def test_improve_with_deepseek_sends_clean_groups(client, auth, learning, deepseek):
    for message in ("hacen envios a rosario", "mandan paquetes al interior", "llegan hasta cordoba capital"):
        chat([(0, "in", message + " soy ramona"), (20, "op", "si Ramona, consultas a ana@mail.com")])
    learn(client, auth)
    with SessionLocal() as db:
        for contact in db.scalars(select(Contact)):
            contact.name = "Ramona Quiroga"
        ids = [s.id for s in db.scalars(select(BotSuggestion).where(BotSuggestion.type == "faq"))]
        db.commit()
    deepseek.content = json.dumps({"sugerencias": [{"ids": ids, "titulo": "Envíos", "respuesta": "Sí <NOMBRE>, por correo"}]})
    assert 0 < client.get("/bot/learning/improve", headers=auth).json()["cost_usd"] < 0.01
    client.post("/bot/learning/improve", headers=auth)
    bot_suggestions.improve()
    sent = json.dumps(deepseek.sent(), ensure_ascii=False)
    assert "amona" not in sent and "<NOMBRE>" in sent and "ana@mail" not in sent
    assert client.get("/bot/learning", headers=auth).json()["improve"]["added"] == 1
    (item,) = client.get("/bot/learning/suggestions", headers=auth).json()
    r = client.post(f"/bot/learning/suggestions/{item['id']}/approve", json={}, headers=auth)
    assert r.status_code == 422  # quedó una marca: hay que editarla antes


def test_improve_reports_the_provider_error(client, auth, learning, deepseek):
    chat([(0, "in", "hacen envios a rosario"), (20, "op", "si, por correo")])
    learn(client, auth)
    deepseek.status = 402
    client.post("/bot/learning/improve", headers=auth)
    bot_suggestions.improve()
    job = client.get("/bot/learning", headers=auth).json()["improve"]
    assert job["status"] == "error" and "saldo insuficiente" in job["error"]
    assert bot_learning.ai_enabled()  # sigue configurada, en pausa
