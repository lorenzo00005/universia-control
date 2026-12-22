"""Datos personales en los textos del modo aprendizaje: se enmascaran antes de guardarlos."""
import re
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
_PLACEHOLDER = re.compile(r"\[[^\[\]\n]{1,20}\]")
# Los que ponen estas funciones (para no dejar que uno le llegue a un cliente)
_MASKS = re.compile(r"\[(?:mail|cbu|alias|teléfono|número|clave)\]", re.IGNORECASE)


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
