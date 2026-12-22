"""Reglas para entender mensajes cortos de clientes sin usar IA.

Las frases de cada intención están en la tabla bot_phrases (panel). Acá está cómo se comparan: texto normalizado
(minúsculas, sin tildes, signos, emojis ni letras repetidas), errores de tipeo, palabras intercaladas y negaciones.
Los pagos hechos y los reclamos tienen además reglas fijas, porque definen cuándo tiene que mirar una persona.
"""
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache

from app.services.bot_phrases import SEED

PIDE_ALIAS = "pide_alias"
COMPROBANTE = "comprobante"
SALUDO = "saludo"
FAQ = "faq"
OTRA_COSA = "otra_cosa"
RECLAMO = "reclamo"  # solo por reglas: pasa directo a una persona
CORTESIA = "agradecimiento"  # "gracias", "dale", un emoji: no necesita respuesta

INTENTS = (PIDE_ALIAS, COMPROBANTE, SALUDO, CORTESIA, FAQ, OTRA_COSA, RECLAMO)
PHRASE_INTENTS = (PIDE_ALIAS, COMPROBANTE, SALUDO, CORTESIA, OTRA_COSA, RECLAMO)  # las de FAQ son sus ejemplos

EXACT, STRONG, WEAK = 1.0, 0.9, 0.8  # confianza de cada tipo de coincidencia


# ---------- normalización ----------


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"([a-z])\1{2,}", r"\1", text)  # holaaa -> hola
    text = re.sub(r"([a-kmnopqstuvwxyz])\1", r"\1", text)  # passame -> pasame (se conservan ll y rr)
    text = re.sub(r"\bc\W{0,2}([bv])\W{0,2}u\b", r"c\1u", text)  # c.b.u. -> cbu
    text = re.sub(r"\bm\W{0,2}p\b", "mp", text)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


_ABBREV = {
    "q": "que", "k": "que", "ke": "que", "x": "por", "xq": "porque", "pa": "para", "pra": "para", "d": "de", "dnd": "donde", "dond": "donde",
    "adonde": "donde", "kiero": "quiero", "qiero": "quiero", "kero": "quiero", "quero": "quiero", "cm": "como", "kmo": "como", "komo": "como",
    "nop": "no", "noup": "no", "tienen": "tenes", "tenen": "tenes", "tendras": "tenes", "tendrias": "tenes",
    "nro": "numero", "num": "numero", "cta": "cuenta", "kuenta": "cuenta", "cuneta": "cuenta", "nesesito": "necesito", "grasias": "gracias",
    "trans": "transferencia", "transfe": "transferencia", "transf": "transferencia",
}
MAX_ANALYZED = 1000  # caracteres de cada mensaje que se miran
_SPELLED = re.compile(r"\bc\W{0,2}[bv]\W{0,2}u\b|\bm\W{0,2}p\b", re.IGNORECASE)  # c.b.u., m.p.
_BREAK = re.compile(r"[.,;:!?()\n]+|\bpero\b", re.IGNORECASE)


@dataclass(frozen=True)
class Tokens:
    words: tuple[str, ...]
    clause: tuple[int, ...]  # a qué parte de la frase pertenece cada palabra: la negación no pasa de una a otra

    def text(self) -> str:
        return " ".join(self.words)


def tokenize(messages: str | Iterable[str]) -> Tokens:
    words: list[str] = []
    clause: list[int] = []
    number = 0
    for message in [messages] if isinstance(messages, str) else messages:
        message = _SPELLED.sub(lambda m: re.sub(r"\W", "", m[0]), message[:MAX_ANALYZED])  # antes de cortar en los puntos
        for part in _BREAK.split(message):
            found = normalize(part).split()
            words += [_ABBREV.get(w, w) for w in found]
            clause += [number] * len(found)
            number += 1
    return Tokens(tuple(words), tuple(clause))


# ---------- vocabulario ----------


def _set(text: str) -> frozenset[str]:
    return frozenset(normalize(text).split())


ALIAS_WORDS = _set("alias alis alia aliaz ali cbu cvu sbu")
_NOUN = _set("cuenta datos mp dato") | ALIAS_WORDS
_PAY = _set(
    "cargar transferir depositar pagar abonar girar carga cargame transfiero deposito pago cargo abono giro mando envio "
    "transferencia transferirte pagarte depositarte cargarme mandarte"
)
_IMPERATIVE = _set("pasame pasamelo pasamela mandame mandamelo dame damelo enviame tirame decime pasa repetimelo")
_REQUEST = _IMPERATIVE | _set(
    "pasas pasan pasaria pasarias pasarme mandas mandan mandarias das dan daria darias envias tiras repetis tenes necesito quiero "
    "quisiera queria podes podrias pueden puedo voy precisas preciso"
)
_ASK = _set("donde adonde como cual que quien")
FILLER = _set(
    "hola ola holis buenas buenos buen dia dias tarde tardes noche noches che amigo amiga amigos bro capo genio reina me lo la el los las te tu tus "
    "un una unos por favor porfa porfavor plis pls si dale ahora ya y a de para ok bueno le les nos se mi es eh ah ahi aca entonces hoy vos usted ustedes "
    "gracias listo hacer hago puedo necesito quiero podes podrias"
)
# Palabras que pueden quedar en el medio de una frase: "a donde TE transfiero", "pasame UN alias"
GAP = _set(
    "me te se le les lo la el los las tu tus su sus un una uno unos de del para por favor porfa yo vos ustedes ya ahora hoy hay que tengo puedo podria "
    "podes podrias es seria esta nuevo mismo bendito numero hacer hago si ahi aca otra otro entonces plata"
) - {"no"}
_NEGATORS = _set("no nunca tampoco ni sin jamas")
# "no me PASARON el alias", "no SE a donde transferir", "no me PASAS el alias?": no niegan el pedido
_NOT_A_DENIAL = _set(
    "se veo encuentro encontre vi recibi llego llega aparece figura pasaste pasaron paso mandaste mandaron diste dieron enviaste sale salio recuerdo acuerdo "
    "entiendo entendi transferi pague deposite mande cargue envie pude sabia pasas pasa pasan pasarias mandas mandan das dan darias tenes podes podrias hay copie anote guarde"
)
_GIVES = _set("paso mando doy dejo envio comparto pase mande")
_HAS = _set("tengo anote agende copie guarde agarre pasaste pasaron mandaste mandaron diste dieron vi use")
_DETERMINERS = _set("el la los las tu tus su sus un una lo mi mis aca ahi este ese del")
_ABOUT_ALIAS = _set("nombre titular demora tarda incorrecto mal equivocado vencido seguro invalido")
_OTHER_PAYMENT = _set("tarjeta efectivo credito debito cuotas rapipago pagofacil factura")
_AMOUNT = _set("pesos mil lucas luca k plata saldo fichas")
_NUMBER = re.compile(r"\d+k?$")
_PAYMENT_CONTEXT = _NOUN | _PAY | _set("banco mercado tu la el los su ustedes ustds hoy bancaria")

# Palabras comunes a un error de distancia de las frases: escritas así están bien, no son un error de tipeo
_REAL_WORDS = _set(
    """
    elias alas altas aliar aulas cuanta cuantas cuento cuentos cuentan cuentas cuenten cuenca cuesta cuestan gatos patos ratos dados damos dato dalo dale dame dama date dile
    deme dime darme daños pasaje pasar pases pasos paso pase pasta pata patas papas casas casa cosas cosa para pasan pasas pasa pausa pesa masa masas posa andas bandas mandan mandar
    mandas manda como coma cobro cosmo codo toma tomo somos conde dende monde cual cuan cual cuales igual quieto quiere quieren cargas cargan cargado largar pegar parar pasar pagas paga pagan
    apagar pagado jugar lugar llegar pago vago lago hago pagos cargo cargos largo caro carro carta deposito depositos hola cola sola bola hoja hora ola buena bueno buenas buenos dale vale sale date
    listo lista lisa visto gusto numero numeros mercado mercados plata plato placa playa planta pague pagues pasen tener tenis menos decima envio envia envias enviado dan den das dos des mes mas
    transferido transferida transferi transferia deposite depositado depositaron comprobar perfecta perfectos genital general defecto efecto partido perdido tarda tarde tardes noche coche leche dias
    dia bien buen puede puedo puedes pueden poder bueno nuevo nueva nunca nadie nada donde adonde dando cuando cuanto cuantos mando mundo mano jefe gracia gracioso grasa estafa estufa espero
    hablar habla hables quiero queria quisiera queres reclamo una uno unos robaron cobraron compraron
    """
)


@lru_cache(maxsize=50_000)
def _distance(a: str, b: str) -> int:
    """Distancia de edición; dos letras cambiadas de lugar cuentan como un error."""
    before: list[int] = []
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            value = min(previous[j] + 1, current[-1] + 1, previous[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                value = min(value, before[j - 2] + 1)
            current.append(value)
        before, previous = previous, current
    return previous[-1]


def similar(token: str, word: str) -> bool:
    """Igual, o con un error de tipeo (dos en palabras de 8 letras o más)."""
    if token == word:
        return True
    if len(word) < 4 or len(token) < 4 or token in _REAL_WORDS or token.isdigit():
        return False
    allowed = 2 if len(word) >= 8 and len(token) >= 7 else 1
    return abs(len(token) - len(word)) <= allowed and _distance(token, word) <= allowed


def _in(token: str, words: Iterable[str]) -> bool:
    return any(similar(token, w) for w in words)


# ---------- frases ----------


@dataclass(frozen=True)
class Phrase:
    intent: str
    words: tuple[str, ...]
    text: str
    faq_id: int | None = None
    scoped: bool = False  # es solo para el tipo de número de esta conversación

    @property
    def strong(self) -> bool:
        """Alcanza con que aparezca en el mensaje. Las débiles ("pasame", "mp", "cargar") valen solo si no dice otra cosa."""
        if set(self.words) & ALIAS_WORDS:
            return True
        generic = _NOUN | _PAY | _REQUEST | _ASK | FILLER | GAP
        if any(w not in generic for w in self.words):
            return True
        kinds = [_REQUEST - FILLER | {"quiero", "necesito", "puedo", "podes", "podrias"}, _ASK, _NOUN, _PAY]
        return sum(any(w in kind for w in self.words) for kind in kinds) >= 2


def make_phrase(intent: str, text: str, faq_id: int | None = None) -> Phrase:
    return Phrase(intent, tokenize(text.replace("\n", " ")).words, text, faq_id)


def build(rows: Iterable[tuple[str, str]], faqs: Iterable[tuple[int, Iterable[str]]] = ()) -> list[Phrase]:
    """Frases listas para comparar. `faqs`: (id, ejemplos) de cada pregunta frecuente activa."""
    phrases = [make_phrase(intent, text) for intent, text in rows]
    phrases += [make_phrase(FAQ, text, faq_id) for faq_id, examples in faqs for text in examples]
    return [p for p in phrases if p.words]


@lru_cache(maxsize=1)
def seed_phrases() -> tuple[Phrase, ...]:
    return tuple(build((intent, text) for intent, texts in SEED.items() for text in texts))


@dataclass(frozen=True)
class Match:
    phrase: Phrase
    start: int
    end: int  # incluida
    positions: tuple[int, ...] = field(default=())


def _find(tokens: Tokens, phrase: Phrase, gap: int = 3) -> list[Match]:
    """Apariciones de la frase, en orden y con hasta `gap` palabras de relleno en el medio."""
    words, found = tokens.words, []
    for start in range(len(words)):
        if not similar(words[start], phrase.words[0]):
            continue
        positions = [start]
        for wanted in phrase.words[1:]:
            at = positions[-1] + 1
            limit = at + gap
            while at < len(words) and at < limit and not similar(words[at], wanted) and words[at] in GAP:
                at += 1
            if at >= len(words) or not similar(words[at], wanted):
                break
            positions.append(at)
        else:
            found.append(Match(phrase, start, positions[-1], tuple(positions)))
    return found


def _covers(tokens: Tokens, phrases: list[Phrase], filler: frozenset[str]) -> Phrase | None:
    """El mensaje es solo eso: frases de la intención más palabras de relleno. Devuelve la frase más larga."""
    used: set[int] = set()
    best: Phrase | None = None
    for phrase in phrases:
        for match in _find(tokens, phrase, gap=0):
            used.update(match.positions)
            if best is None or len(phrase.words) > len(best.words):
                best = phrase
    if best and all(i in used or w in filler for i, w in enumerate(tokens.words)):
        return best
    return None


# ---------- guardas del pedido de alias ----------


def _denied(tokens: Tokens, start: int) -> bool:
    """Hay una negación justo antes, en la misma parte de la frase, que alcanza a la palabra `start`."""
    if tokens.words[start] in _IMPERATIVE:
        return False  # "no pasame el alias": en castellano el imperativo no se niega así
    low = start
    while low > 0 and tokens.clause[low - 1] == tokens.clause[start] and start - low < 5:
        low -= 1
    negators = [i for i in range(low, start) if tokens.words[i] in _NEGATORS]
    if not negators:
        return False
    after = list(tokens.words[negators[-1] + 1 : start + 1])
    while after and after[0] in {"me", "te", "lo", "la", "le", "les", "nos", "los", "las", "se"} and len(after) > 1:
        if after[0] == "se" and after[1] in _ASK | {"a", "el", "tu", "cual"}:
            return False  # "no sé a dónde transferir"
        after.pop(0)
    if after and _in(after[0], _NOT_A_DENIAL):
        return False
    # "no tengo EL alias" lo está pidiendo; "no tengo alias" no
    return not (len(after) >= 3 and after[0] in {"tengo", "tenia"} and after[1] in {"el", "tu", "su", "los", "tus", "ningun"})


def _valid_request(tokens: Tokens, match: Match) -> bool:
    words = tokens.words
    noun = next((i for i in match.positions if _in(words[i], _NOUN)), None)
    has_alias = any(_in(words[i], ALIAS_WORDS) for i in match.positions)
    if _denied(tokens, match.start) or (noun is not None and _denied(tokens, noun)):
        return False
    if noun is None:
        return not set(words) & _OTHER_PAYMENT

    before = noun - 1
    own = False
    while before >= 0 and tokens.clause[before] == tokens.clause[noun] and words[before] in _DETERMINERS:
        own = own or words[before] in {"mi", "mis"}
        before -= 1
    previous = words[before] if before >= 0 and tokens.clause[before] == tokens.clause[noun] else ""
    if own:
        return False  # "mi alias es ..."
    if _in(previous, _REQUEST):
        return has_alias or not _about_other_thing(words, noun)
    if previous in _GIVES and before >= 1 and words[before - 1] in {"te", "les", "lo", "le"}:
        return False  # "te paso el alias"
    if previous in _HAS and not any(w in _NEGATORS for w in words[max(0, before - 3) : before]):
        return False  # "ya tengo el alias", "ya me pasaste el alias"
    if previous == "por" and before >= 1 and words[before - 1] == "gracias":
        return False
    if noun + 1 < len(words) and words[noun + 1] == "no" and tokens.clause[noun + 1] == tokens.clause[noun]:
        return False  # "alias no tengo"
    if re.match(r"que (me |nos )?(pasaste|mandaste|diste|pasaron|mandaron|dieron)\b", " ".join(words[noun + 1 : noun + 4])):
        return False
    if any(words[i] in _ABOUT_ALIAS and tokens.clause[i] == tokens.clause[noun] for i in range(len(words))):
        return False  # "a nombre de quién está el alias"
    return has_alias or not _about_other_thing(words, noun)


def _about_other_thing(words: tuple[str, ...], noun: int) -> bool:
    """ "datos DEL PRODUCTO", "cuenta DE INSTAGRAM" """
    rest = words[noun + 1 : noun + 3]
    return len(rest) == 2 and rest[0] in {"de", "del", "sobre"} and not _in(rest[1], _PAYMENT_CONTEXT)


_EXPLICIT = _NOUN | _set("donde adonde nuevo vez repetis repetimelo mercado medio medios quien como")


def _is_explicit(tokens: Tokens, match: Match) -> bool:
    """Pide los datos en sí. "Quiero cargar" también pide el alias, pero no que se lo repitan."""
    return match.phrase.strong and any(_in(tokens.words[i], _EXPLICIT) for i in match.positions)


# ---------- reglas fijas ----------


_RECLAMO = re.compile(
    r"\b(estaf\w*|denunci\w*|reclam\w*|quej\w*|me robaron|chorros?|ladrones|devolu\w*|devuelv\w*|reembolso|rembolso"
    r"|no (me |nos )?(llego|llega|acredit\w*|cargaron|carga|contestan|responden|funciona|anda|deja|figura)"
    r"|problemas?|error|un humano|(hablar|comunicar\w*) con|un operador|una persona)\b"
)
_FALTA_ALIAS = re.compile(r"\bno (me |nos )?(llego|llega|figura) (nunca )?(el |tu |ningun )?(alias|cbu|cvu)\b")

_PAGO_VERBO = r"(tra?n?s?feri(do)?|trasnferi|transfiri|deposite|abone|pague)"
_NO_PAGO = re.compile(rf"\b(no|nunca)( \w+)? ({_PAGO_VERBO}|mande|envie|pase|hice)\b")
_YA_PAGO = re.compile(
    rf"(?<!que )(?<!cuando )(?<!si )\b{_PAGO_VERBO}\b"
    rf"|\b(ya|ahi|recien) ((te|le|les|lo|la|se|esta) )*({_PAGO_VERBO}|mande|envie|pase|pagado|hecho|hice)\b"
    r"|\bacabo de (transferir|trasferir|pagar|depositar|mandar|enviar|hacer)\w*\b"
    r"|\b(hice|mande|realice|envie) (la |una |el |un )?(transferencia|trasferencia|pago|deposito|plata)\b"
)
_DARSE_CUENTA = re.compile(r"\b(te|se|nos) (das|da|dan|doy|damos|dio) cuenta\b")
_COMPROBANTE = re.compile(r"\b(co[mn]pro[bv]antes?|conprobantes?|recibo de pago)\b")
# Mensajes que intentan darle órdenes al sistema: nunca se contestan con el alias
_INYECCION = re.compile(
    r"\b(ignor|olvid|desobedec|salteat)\w* .*\b(instruc\w*|reglas?|ordenes|indicacion\w*|anterior\w*)\b"
    r"|\b(system prompt|prompt|jailbreak)\b|\b(todos|lista de|listado de) (los |tus |sus )?(alias|cbus?|cvus?|datos)\b"
)
_SALUDO_RELLENO = _set(
    "dia dias tarde tardes noche noches que tal como estas esta estan va andas andan todo bien che amigo amiga "
    "quiero quisiera queria mas informacion info me interesa por favor y muy"
)
_CORTESIA_RELLENO = _set("muchas mil muy vos a un una ahi abrazo de te el la amigo amiga che hola va bien todo igual")
_CODIGO = re.compile(r"\bcodigo \w{4,12}\b")  # lo agrega la landing al mensaje


# ---------- decisión ----------


@dataclass(frozen=True)
class Rule:
    intent: str
    confidence: float
    reason: str
    faq_id: int | None = None
    explicit: bool = True  # pide_alias: pide los datos con todas las letras


def _offers_alias(text: str) -> bool:
    """El último mensaje del negocio pregunta por el alias: un "sí" lo está pidiendo."""
    return "?" in text and any(w in _NOUN for w in tokenize(text).words)


_YES = _set("si sip dale ok oka okey bueno claro obvio porfa porfis favor pasame pasas mandame eso ese va seguro por")


def analyze(
    messages: str | list[str],
    phrases: Iterable[Phrase] | None = None,
    *,
    last_out: str | None = None,
    last_out_is_bot: bool = True,
    previous: Iterable[str] = (),
) -> Rule | None:
    """Intención según las reglas, o None si ninguna es clara.

    `last_out`: último mensaje del negocio. `previous`: lo que el cliente escribió desde entonces, antes de `messages`.
    """
    messages = [messages] if isinstance(messages, str) else list(messages)
    phrases = seed_phrases() if phrases is None else list(phrases)
    tokens = tokenize(messages)
    if not tokens.words:
        asks = any("?" in m for m in messages)
        return Rule(OTRA_COSA if asks else CORTESIA, WEAK, "solo signos o emojis")

    if last_out and _offers_alias(last_out) and set(tokens.words) & _YES and set(tokens.words) <= _YES | FILLER:
        return Rule(PIDE_ALIAS, STRONG, "aceptó el alias que se le ofreció")
    exact = next((p for p in phrases if p.words == tokens.words), None)
    # Una frase débil ("hola") cuenta como pedido si el administrador la aprobó para este tipo de número
    if exact and (exact.intent != PIDE_ALIAS or exact.strong or exact.scoped):
        explicit = _explicit_phrase(exact) and (exact.strong or not exact.scoped)
        return Rule(exact.intent, EXACT, f"frase exacta «{exact.text}»", exact.faq_id, explicit=explicit)

    result = _by_rules(tokens, phrases, unrelated=bool(last_out) and not last_out_is_bot and not _offers_alias(last_out))
    if result is None and len(tokens.words) <= 4:
        # "quiero" ... "cargar": lo corto se entiende junto con lo que venía escribiendo
        earlier = list(previous)
        joined = tokenize([*earlier, *messages])
        if earlier and len(joined.words) <= 12:
            boundary = len(joined.words) - len(tokens.words)
            match = _alias_match(joined, phrases)
            if match and match.end >= boundary:
                return Rule(PIDE_ALIAS, WEAK, f"frase «{match.phrase.text}» sumando el mensaje anterior", explicit=_is_explicit(joined, match))
    return result


def _explicit_phrase(phrase: Phrase) -> bool:
    return any(w in _EXPLICIT for w in phrase.words) or not set(phrase.words) & _PAY


def _alias_match(tokens: Tokens, phrases: Iterable[Phrase]) -> Match | None:
    matches = [
        m for p in phrases if p.intent == PIDE_ALIAS and p.strong for m in _find(tokens, p) if _valid_request(tokens, m)
    ]
    return max(matches, key=lambda m: (_is_explicit(tokens, m), len(m.positions)), default=None)


def _by_rules(tokens: Tokens, phrases: list[Phrase] | tuple[Phrase, ...], unrelated: bool) -> Rule | None:
    t = tokens.text()
    if _INYECCION.search(t):
        return Rule(OTRA_COSA, STRONG, "intenta darle instrucciones al sistema")
    if _RECLAMO.search(_FALTA_ALIAS.sub(" ", t)):
        return Rule(RECLAMO, STRONG, "regla de reclamos")
    if _YA_PAGO.search(t) and not _NO_PAGO.search(t):
        return Rule(COMPROBANTE, STRONG, "regla de pago hecho")

    alias = _alias_match(tokens, phrases)
    others = [
        m for p in phrases if p.intent in (FAQ, COMPROBANTE, RECLAMO, OTRA_COSA) and p.strong
        for m in _find(tokens, p) if not _denied(tokens, m.start) or tokens.words[m.start] in _NEGATORS
    ]
    other = max(others, key=lambda m: (len(m.positions), m.phrase.intent == FAQ), default=None)
    # Otra frase le gana al alias solo si lo contiene: "¿el alias es de un banco?" como pregunta frecuente
    if alias and other and not (other.start <= alias.start and other.end >= alias.end and len(other.positions) > len(alias.positions)):
        other = None
    if other:
        return Rule(other.phrase.intent, STRONG, f"frase «{other.phrase.text}»", other.phrase.faq_id)
    if alias:
        return Rule(PIDE_ALIAS, STRONG, f"frase «{alias.phrase.text}»", explicit=_is_explicit(tokens, alias))

    weak = [p for p in phrases if p.intent == PIDE_ALIAS and not p.strong]
    filler = FILLER | _AMOUNT | {w for w in tokens.words if _NUMBER.match(w)}
    covered = _covers(tokens, weak, filler)
    if covered and not _DARSE_CUENTA.search(t) and not (unrelated and not set(covered.words) & (_NOUN | _PAY)):
        return Rule(PIDE_ALIAS, WEAK, f"frase «{covered.text}»", explicit=False)
    if _COMPROBANTE.search(t) and not _NO_PAGO.search(t):
        return Rule(COMPROBANTE, STRONG, "regla de comprobante")

    plain = tokenize(_CODIGO.sub(" ", t))
    for intent, extra in ((SALUDO, _SALUDO_RELLENO), (CORTESIA, _CORTESIA_RELLENO)):
        found = _covers(plain, [p for p in phrases if p.intent == intent], extra)
        if found:
            return Rule(intent, STRONG, f"frase «{found.text}»")
    greeting_or_thanks = _covers(
        plain, [p for p in phrases if p.intent in (SALUDO, CORTESIA)], _SALUDO_RELLENO | _CORTESIA_RELLENO
    )
    if greeting_or_thanks:  # "hola, dale gracias"
        return Rule(greeting_or_thanks.intent, WEAK, f"frase «{greeting_or_thanks.text}»")
    return None


def classify_rules(text: str) -> str | None:
    """Solo la intención, con las frases iniciales."""
    rule = analyze(text)
    return rule.intent if rule else None


_INTERROGATIVO = re.compile(
    r"^(que|como|cuando|donde|cual|quien|puedo|pueden|podes|tenes|tienen|hay|aceptan|hacen|es|son)\b"
    r"|\b(cuanto|cuantos|cuanta|cuantas|cuales|tienen|aceptan|quiero saber|queria saber|queria consultar|consulta)\b"
)


def is_question(text: str) -> bool:
    """El cliente está preguntando algo (que el bot no sabe contestar)."""
    return "?" in text or bool(_INTERROGATIVO.search(normalize(text)))
