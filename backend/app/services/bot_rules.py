"""Reglas para entender mensajes cortos de clientes sin usar IA.

Se comparan contra el texto normalizado: minúsculas, sin tildes ni signos y sin letras repetidas.
"""
import re
import unicodedata

PIDE_ALIAS = "pide_alias"
COMPROBANTE = "comprobante"
SALUDO = "saludo"
OTRA_COSA = "otra_cosa"
RECLAMO = "reclamo"  # solo por reglas: pasa directo a una persona
CORTESIA = "cortesia"  # "gracias", "dale", un emoji: no necesita respuesta


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"(\w)\1{2,}", r"\1", text)  # holaaa -> hola
    return " ".join(re.sub(r"[^a-z0-9ñ]+", " ", text).split())


_RECLAMO = re.compile(
    r"\b(estaf\w*|denunci\w*|reclam\w*|quej\w*|me robaron|chorros?|ladrones|devolu\w*|devuelv\w*|reembolso"
    r"|no (me |nos )?(llego|llega|acredit\w*|cargaron|carga|contestan|responden|funciona|anda|deja|figura)"
    r"|problemas?|error|un humano|(hablar|comunicar\w*) con|un operador|una persona)\b"
)

_PAGO_VERBO = r"(tra?n?s?feri(do)?|trasnferi|transfiri|deposite|abone|pague)"
_NO_PAGO = re.compile(rf"\b(no|nunca)( \w+)? ({_PAGO_VERBO}|mande|envie|pase|hice)\b")
_YA_PAGO = re.compile(
    rf"(?<!que )(?<!cuando )(?<!si )\b{_PAGO_VERBO}\b"
    rf"|\b(ya|ahi|recien) ((te|le|les|lo|la|se|esta) )*({_PAGO_VERBO}|mande|envie|pase|pagado|hecho|hice)\b"
    r"|\bacabo de (transferir|trasferir|pagar|depositar|mandar|enviar|hacer)\w*\b"
    r"|\b(hice|mande|realice|envie) (la |una |el |un )?(transferencia|trasferencia|pago|deposito|plata)\b"
)
_COMPROBANTE = re.compile(r"\b(co[mn]pro[bv]antes?|conprobantes?|recibo de pago)\b")

_ALIAS = re.compile(r"\b(alias|aliaz|alia|alis|allias|alais|alyas|cbu|cvu|sbu|datos (para|de|bancarios)\b.*|los datos)\b")
_NO_ES_CUENTA = re.compile(r"\b(doy|das|dan|di|dio|dar|darme|darte|darse|en|mi|mis|abrir|abro|crear|cree) (una |la |mi )?(cuenta|cta)\b")
_CUENTA = re.compile(r"\b(cuenta|cta)\b")
_DONDE_PAGO = re.compile(
    r"\b(donde|adonde|como|a que|a quien|quiero|quisiera)\b.*\b(transfier\w*|transferir\w*|trasferir\w*|deposit(o|ar)|pago|pagar|abonar?)\b"
)
# "me pasás?" a secas pide el alias; "pasame el link" no
_PASAME = re.compile(r"\b(me|melo) (pasa|pasas|pasaria|pasarias|pasan)\b|\b(pasame|pasas|pasamelo|pasamela|pasa)\b")
_PASAME_RELLENO = set(
    "hola ola holis buenas buenos buen dia dias tarde tardes noche noches che amigo amiga me lo la el te tu "
    "pasa pasas pasaria pasarias pasan pasame pasamelo pasamela podes podrias por favor porfa porfavor plis si dale ahora ya y".split()
)

_SALUDO = set("hola ola holis holi buenas buenos buen hey ey hello saludos".split())
_SALUDO_RELLENO = _SALUDO | set(
    "dia dias tarde tardes noche noches que tal como estas esta estan va andas andan todo bien che amigo amiga "
    "quiero quisiera queria mas informacion info me interesa por favor y muy".split()
)
_CORTESIA = set(
    "gracias muchas mil ok oka okey okis dale listo genial perfecto barbaro buenisimo joya excelente si no bueno bien "
    "de acuerdo entendido ah aah jaja jajaja jaj jeje vos a un ahi abrazo saludos igualmente nada recibido va".split()
)
_CODIGO = re.compile(r"\bcodigo \w{4,12}\b")  # lo agrega la landing al mensaje


def classify_rules(text: str) -> str | None:
    """Intención según las reglas, o None si ninguna aplica."""
    t = normalize(text)
    if not t:
        return OTRA_COSA if "?" in text else CORTESIA
    if _RECLAMO.search(t):
        return RECLAMO
    if _YA_PAGO.search(t) and not _NO_PAGO.search(t):
        return COMPROBANTE
    words = set(t.split())
    if _ALIAS.search(t) or _DONDE_PAGO.search(t):
        return PIDE_ALIAS
    if _CUENTA.search(t) and not _NO_ES_CUENTA.search(t):
        return PIDE_ALIAS
    if _PASAME.search(t) and words <= _PASAME_RELLENO:
        return PIDE_ALIAS
    if _COMPROBANTE.search(t):
        return COMPROBANTE
    words = set(_CODIGO.sub(" ", t).split())
    if words & _SALUDO and words <= _SALUDO_RELLENO:
        return SALUDO
    if words and words <= _CORTESIA:
        return CORTESIA
    return None


_INTERROGATIVO = re.compile(
    r"^(que|como|cuando|donde|cual|quien|puedo|pueden|podes|tenes|tienen|hay|aceptan|hacen|es|son)\b"
    r"|\b(cuanto|cuantos|cuanta|cuantas|cuales|tienen|aceptan|quiero saber|queria saber|queria consultar|consulta)\b"
)


def is_question(text: str) -> bool:
    """El cliente está preguntando algo (que el bot no sabe contestar)."""
    return "?" in text or bool(_INTERROGATIVO.search(normalize(text)))
