"""Datos personales en los textos.

- `mask`: lo que el modo aprendizaje guarda en la base.
- `sanitize`: lo que sale hacia un proveedor de IA. Es más estricta: ante la duda, tapa.
"""
import re
import unicodedata
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import BotShift

_MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_CBU = re.compile(r"(?<!\d)\d(?:[ .\-]?\d){21}(?!\d)")  # CBU y CVU: 22 dígitos
# Alias bancario: tres o más palabras separadas por puntos, con alguna letra (no "c.b.u." ni "10.000.000")
_ALIAS = re.compile(r"(?<![\w@./-])(?!www\.)(?=[\w.-]*[^\W\d_])[^\W_]{2,}(?:-[^\W_]+)*(?:\.[^\W_]{2,}(?:-[^\W_]+)*){2,}(?![\w@/])", re.IGNORECASE)
_PHONE = re.compile(r"(?<!\w)\+?\(?\d(?:[ .()\-]{0,2}\d){7,}(?!\w)")  # 8 dígitos o más, con o sin separadores
_PASSWORD = re.compile(r"\b(contrase[nñ]a|clave|password|pass)(\s*[:=]\s*)\S+", re.IGNORECASE)
_DIGITS = re.compile(r"\d{6,}")
_PLACEHOLDER = re.compile(r"\[[^\[\]\n]{1,20}\]|<[A-Z]{3,6}>")
# Los que ponen estas funciones (para no dejar que uno le llegue a un cliente)
_MASKS = re.compile(r"\[(?:mail|cbu|alias|teléfono|número|clave)\]|<(?:TEL|EMAIL|URL|NUM|ALIAS|CLAVE|NOMBRE)>", re.IGNORECASE)


def shift_aliases(db: Session) -> list[str]:
    return [a.strip() for a in db.scalars(select(BotShift.alias)) if a.strip()]


def _literal(aliases: Sequence[str]) -> re.Pattern | None:
    options = "|".join(re.escape(a) for a in sorted(set(aliases), key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{options})(?!\w)", re.IGNORECASE) if options else None


def mask(text: str, aliases: Sequence[str]) -> str:
    text = _PASSWORD.sub(r"\1\2[clave]", text)
    text = _MAIL.sub("[mail]", text)
    literal = _literal(aliases)
    if literal:
        text = literal.sub("[alias]", text)
    text = _CBU.sub("[cbu]", text)
    text = _ALIAS.sub("[alias]", text)
    text = _PHONE.sub("[teléfono]", text)
    return _DIGITS.sub("[número]", text)


def gives_alias(text: str, aliases: Sequence[str]) -> bool:
    """El mensaje entrega un alias de los turnos, un CBU/CVU o algo con forma de alias."""
    text = _MAIL.sub(" ", text)
    literal = _literal(aliases)
    return bool((literal and literal.search(text)) or _CBU.search(text) or _ALIAS.search(text))


def without_placeholders(text: str) -> str:
    return _PLACEHOLDER.sub(" ", text)


def has_masked_data(text: str) -> bool:
    return bool(_MASKS.search(text))


# ---------- antes de mandar a un proveedor de IA ----------

_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\u00ad]")
_ANY_MAIL = re.compile(r"[^\s@<>]+@[^\s@<>]+|[^\s@<>]+ @ [\w-]+(?:\.[\w-]+)+")
_URL = re.compile(
    r"(?:https?://|www\.)\S+"
    r"|(?<![\w@.-])(?:wa\.me|t\.me|(?:[a-z0-9-]+\.)+(?:com|net|org|ar|io|app|link|ly|gob|tv|info|online|site|store|shop|xyz|bet))"
    r"(?:\.[a-z]{2})?(?![\w-]|\.\w)(?:[/?#:]\S*)?",
    re.IGNORECASE,
)
_HANDLE = re.compile(r"(?<![\w@])@\w[\w.]{2,}")
# "mi alias es pepito", "alias: TIENDASOL". Un alias tiene 6 letras o más
_NAMED_ALIAS = re.compile(r"(\balias(?:\s+(?:es|nuevo|nueva))*\s*[:=]\s*|\balias\s+es\s+)([\w-]{6,})", re.IGNORECASE)
_WORD = re.compile(r"(?<![\w.<-])[^\W_]+(?:(?:[._-]| \. )[^\W_]+)*(?![\w>])")
_AMOUNT = re.compile(r"[\d.,]+(?:mil|k|m|lucas|palos|pesos|ars|usd|hs|hrs|min|dias|am|pm)?", re.IGNORECASE)
_NUMBER = re.compile(r"\+? ?\(?\d(?:[ .()\-\t\u00a0]{0,3}\d)*")
_CUIT = re.compile(r"(?:20|2[3-7]|30|33|34)[ -]\d{8}[ -]\d")
_LOCAL_PHONE = re.compile(r"\d{4}[ -]\d{4}")
_LETTERS = {"a": "aáàäâã", "e": "eéèëê", "i": "iíìïî", "o": "oóòöôõ", "u": "uúùüû", "n": "nñ", "c": "cç"}
# Partes de un nombre que también son palabras corrientes: taparlas no protege nada y arruina el mensaje
_COMMON = frozenset(
    "al ar da de del di do el en es la las le lo los me mi no ok para por que se si su te tu un una y ya con sin "
    "hola buenas buenos dia dias tardes noches gracias dale listo bueno perfecto alias aliass cbu cvu cuenta numero datos dato "
    "pasame pasas pasa mandame quiero queria necesito cargar carga pagar pago pague transferir transferi comprobante cliente clienta "
    "porfa favor".split()
)


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def _loose(word: str) -> str:
    """La palabra escrita con o sin acentos."""
    return "".join(f"[{_LETTERS[c]}]" if c in _LETTERS else re.escape(c) for c in _plain(word))


def _any(options: Sequence[str]) -> re.Pattern | None:
    joined = "|".join(sorted(set(options), key=len, reverse=True))
    return re.compile(rf"<[A-Z]+>|(?<!\w)(?:{joined})(?!\w)", re.IGNORECASE) if joined else None


def _replace(pattern: re.Pattern | None, mark: str, text: str) -> str:
    """Reemplaza sin tocar las marcas ya puestas."""
    return pattern.sub(lambda m: m[0] if m[0].startswith("<") else mark, text) if pattern else text


def _alias_or_same(match: re.Match) -> str:
    """Tapa palabras con forma de alias: partes unidas por punto o guion, o letras mezcladas con números."""
    word = match[0]
    parts = [p for p in re.split(r"[ ._-]+", word) if p]
    if _AMOUNT.fullmatch(word) or not any(c.isalpha() for c in word):
        return word
    if len(parts) > 1:
        if len("".join(parts)) < 5 or all(len(p) == 1 or _plain(p) in _COMMON for p in parts):
            return word  # "c.b.u.", "hola.gracias"
        return "<ALIAS>"
    return "<ALIAS>" if len(word) >= 6 and any(c.isdigit() for c in word) else word


def _number_mark(match: re.Match) -> str:
    raw = match[0]
    lead = raw[: len(raw) - len(raw.lstrip())]
    raw = raw.strip()
    digits = sum(c.isdigit() for c in raw)
    if digits < 6:
        return match[0]
    if raw.startswith("+"):
        phone = digits <= 15
    elif _CUIT.fullmatch(raw):
        phone = False
    else:
        phone = 10 <= digits <= 14 or bool(_LOCAL_PHONE.fullmatch(raw))
    return lead + ("<TEL>" if phone else "<NUM>")


def sanitize(text: str, aliases: Sequence[str] = (), names: str | Sequence[str] | None = None) -> str:
    """Texto sin datos personales: teléfonos, mails, links, números largos, alias, claves y el nombre del contacto."""
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    text = _PASSWORD.sub(r"\1\2<CLAVE>", text)
    text = _ANY_MAIL.sub("<EMAIL>", text)
    own = [[_loose(p) for p in re.split(r"[\s._-]+", a) if p] for a in aliases]
    text = _replace(_any([r"[\s._-]*".join(parts) for parts in own if parts]), "<ALIAS>", text)
    text = _URL.sub("<URL>", text)
    text = _HANDLE.sub("<ALIAS>", text)
    text = _NAMED_ALIAS.sub(lambda m: m[0] if _plain(m[2]) in _COMMON else m[1] + "<ALIAS>", text)
    text = _WORD.sub(_alias_or_same, text)
    text = _NUMBER.sub(_number_mark, text)
    names = [names] if isinstance(names, str) else names or []
    words = [w for name in names for w in re.findall(r"[^\W\d_]{2,}", unicodedata.normalize("NFKC", name))]
    return _replace(_any([_loose(w) for w in words if _plain(w) not in _COMMON]), "<NOMBRE>", text)
