"""Pestaña Bot: instrucciones, preguntas frecuentes, frases por intención, "Probar" y registro (solo administradores)."""
from pathlib import PurePath

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_admin
from app.models import BotDecision, BotFaq, BotInstructionVersion, BotPhrase, Contact, Conversation, User, utcnow
from app.schemas import (
    BotCorrectionIn,
    BotDecisionOut,
    BotFaqIn,
    BotFaqOut,
    BotInstructionsIn,
    BotInstructionsOut,
    BotPhraseIn,
    BotPhraseOut,
    BotPhraseUpdate,
    BotTestIn,
    BotTestOut,
    BotVersionOut,
    ContactOut,
)
from app.services import bot_brain
from app.services.bot import DECISIONS_KEPT, bot_settings
from app.services.bot_brain import SCOPE_ALL
from app.services.bot_rules import FAQ, normalize

router = APIRouter(prefix="/bot", tags=["bot"], dependencies=[Depends(require_admin)])

MAX_INSTRUCTIONS = 20_000
VERSIONS_KEPT = 20
MAX_FAQS = 60
MAX_PHRASES = 1500
MAX_EXAMPLES = 50
MAX_PHRASE_CHARS = 300


def _invalid(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


# ---------- instrucciones ----------


def _instructions_out(db: Session) -> BotInstructionsOut:
    rows = db.execute(
        select(BotInstructionVersion, User.name)
        .outerjoin(User, User.id == BotInstructionVersion.created_by)
        .order_by(BotInstructionVersion.id.desc())
        .limit(VERSIONS_KEPT)
    ).all()
    return BotInstructionsOut(
        text=bot_settings(db).instructions,
        max_chars=MAX_INSTRUCTIONS,
        versions=[
            BotVersionOut(id=v.id, created_at=v.created_at, author=name, chars=len(v.text), preview=v.text[:160])
            for v, name in rows
        ],
    )


def _save_instructions(db: Session, text: str, user: User) -> None:
    text = text.replace("\r\n", "\n").replace("\x00", "").strip()
    if len(text) > MAX_INSTRUCTIONS:
        raise _invalid(f"Las instrucciones tienen {len(text)} caracteres: el máximo es {MAX_INSTRUCTIONS}")
    config = bot_settings(db)
    if text == config.instructions:
        return
    config.instructions = text
    db.add(BotInstructionVersion(text=text, created_by=user.id))
    db.flush()
    oldest = db.scalar(
        select(BotInstructionVersion.id).order_by(BotInstructionVersion.id.desc()).offset(VERSIONS_KEPT - 1).limit(1)
    )
    if oldest is not None:
        db.execute(delete(BotInstructionVersion).where(BotInstructionVersion.id < oldest))
    db.commit()


@router.get("/instructions", response_model=BotInstructionsOut)
def get_instructions(db: Session = Depends(get_db)):
    return _instructions_out(db)


@router.put("/instructions", response_model=BotInstructionsOut)
def save_instructions(data: BotInstructionsIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    _save_instructions(db, data.text, user)
    return _instructions_out(db)


@router.post("/instructions/versions/{version_id}/restore", response_model=BotInstructionsOut)
def restore_instructions(version_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    version = db.get(BotInstructionVersion, version_id)
    if version is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Esa versión ya no existe")
    _save_instructions(db, version.text, user)
    return _instructions_out(db)


@router.post("/instructions/file", response_model=BotInstructionsIn)
def read_instructions_file(file: UploadFile):
    """Lee un .txt o .md y devuelve el texto para cargarlo en el campo. No guarda nada."""
    if PurePath(file.filename or "").suffix.lower() not in (".txt", ".md"):
        raise _invalid("El archivo tiene que ser .txt o .md")
    raw = file.file.read(MAX_INSTRUCTIONS * 4 + 4)  # UTF-8 usa hasta 4 bytes por letra
    try:
        text = raw.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")  # Bloc de notas viejo de Windows
    if "\x00" in text:
        raise _invalid("El archivo no es de texto")
    text = text.replace("\r\n", "\n").strip()
    if len(text) > MAX_INSTRUCTIONS:
        raise _invalid(f"El archivo supera los {MAX_INSTRUCTIONS} caracteres")
    return BotInstructionsIn(text=text)


# ---------- preguntas frecuentes ----------


def _clean_examples(examples: list[str]) -> list[str]:
    clean: dict[str, str] = {}
    for example in examples:
        example = " ".join(example.split())
        if normalize(example):
            clean.setdefault(normalize(example), example[:MAX_PHRASE_CHARS])
    if len(clean) > MAX_EXAMPLES:
        raise _invalid(f"Hasta {MAX_EXAMPLES} ejemplos por pregunta")
    return list(clean.values())


def _faq_or_404(db: Session, faq_id: int) -> BotFaq:
    faq = db.get(BotFaq, faq_id)
    if faq is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Esa pregunta frecuente no existe")
    return faq


def _fill_faq(faq: BotFaq, data: BotFaqIn) -> None:
    title, answer = data.title.strip(), data.answer.strip()
    if not title or not answer:
        raise _invalid("La pregunta frecuente necesita título y respuesta")
    faq.title, faq.answer, faq.active, faq.examples = title, answer, data.active, _clean_examples(data.examples)
    faq.scope = data.scope or faq.scope or SCOPE_ALL


@router.get("/faqs", response_model=list[BotFaqOut])
def list_faqs(db: Session = Depends(get_db)):
    return db.scalars(select(BotFaq).order_by(BotFaq.id)).all()


def add_faq(db: Session, data: BotFaqIn) -> BotFaq:
    if (db.scalar(select(func.count()).select_from(BotFaq)) or 0) >= MAX_FAQS:
        raise _invalid(f"Hasta {MAX_FAQS} preguntas frecuentes")
    faq = BotFaq()
    _fill_faq(faq, data)
    db.add(faq)
    return faq


@router.post("/faqs", response_model=BotFaqOut, status_code=status.HTTP_201_CREATED)
def create_faq(data: BotFaqIn, db: Session = Depends(get_db)):
    faq = add_faq(db, data)
    db.commit()
    return faq


@router.put("/faqs/{faq_id}", response_model=BotFaqOut)
def update_faq(faq_id: int, data: BotFaqIn, db: Session = Depends(get_db)):
    faq = _faq_or_404(db, faq_id)
    _fill_faq(faq, data)
    db.commit()
    return faq


@router.delete("/faqs/{faq_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_faq(faq_id: int, db: Session = Depends(get_db)):
    db.delete(_faq_or_404(db, faq_id))
    db.commit()


# ---------- frases por intención ----------


def _phrase_text(text: str) -> tuple[str, str]:
    text = " ".join(text.split())[:MAX_PHRASE_CHARS]
    normalized = normalize(text)
    if not normalized:
        raise _invalid("La frase no tiene letras ni números")
    return text, normalized[:MAX_PHRASE_CHARS]


def set_phrase(db: Session, phrase: str, intent: str, scope: str) -> BotPhrase:
    """La frase pasa a significar `intent` en ese alcance, sin cambiar lo que significa en los demás."""
    text, normalized = _phrase_text(phrase)
    rows = {row.scope: row for row in db.scalars(select(BotPhrase).where(BotPhrase.normalized == normalized))}
    same, general = rows.get(scope), rows.get(SCOPE_ALL)
    if scope != SCOPE_ALL and general and general.intent == intent and general.active:
        if same:  # ya vale para todos: la particular sobra (o decía otra cosa)
            db.delete(same)
        return general
    if same is None:
        if (db.scalar(select(func.count()).select_from(BotPhrase)) or 0) >= MAX_PHRASES:
            raise _invalid(f"Hasta {MAX_PHRASES} frases")
        same = BotPhrase(phrase=text, normalized=normalized, scope=scope)
        db.add(same)
    same.intent, same.active = intent, True
    if scope == SCOPE_ALL:
        for other in rows.values():
            if other is not same and other.intent == intent:
                db.delete(other)
    db.flush()
    return same


@router.get("/phrases", response_model=list[BotPhraseOut])
def list_phrases(db: Session = Depends(get_db)):
    return db.scalars(select(BotPhrase).order_by(BotPhrase.intent, BotPhrase.id)).all()


@router.post("/phrases", response_model=BotPhraseOut, status_code=status.HTTP_201_CREATED)
def add_phrase(data: BotPhraseIn, db: Session = Depends(get_db)):
    _, normalized = _phrase_text(data.phrase)
    for existing in db.scalars(select(BotPhrase).where(BotPhrase.normalized == normalized)):
        if existing.scope == data.scope or (existing.scope == SCOPE_ALL and existing.intent == data.intent):
            raise HTTPException(status.HTTP_409_CONFLICT, f"Esa frase ya está en {existing.intent}")
    row = set_phrase(db, data.phrase, data.intent, data.scope)
    db.commit()
    return row


@router.patch("/phrases/{phrase_id}", response_model=BotPhraseOut)
def update_phrase(phrase_id: int, data: BotPhraseUpdate, db: Session = Depends(get_db)):
    row = db.get(BotPhrase, phrase_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Esa frase no existe")
    row.active = data.active
    db.commit()
    return row


@router.delete("/phrases/{phrase_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_phrase(phrase_id: int, db: Session = Depends(get_db)):
    db.execute(delete(BotPhrase).where(BotPhrase.id == phrase_id))
    db.commit()


# ---------- probar ----------


@router.post("/test", response_model=BotTestOut)
def test_bot(data: BotTestIn, db: Session = Depends(get_db)):
    """Simulación: no guarda nada ni manda nada por WhatsApp."""
    if not any(m.strip() for m in data.messages):
        raise _invalid("Escribí al menos un mensaje")
    try:
        return bot_brain.simulate(db, data.messages, now=utcnow(), number_kind=data.number_kind)
    finally:
        db.rollback()


# ---------- registro de decisiones ----------


def _decisions(db: Session, *where) -> list[BotDecisionOut]:
    rows = db.execute(
        select(BotDecision, Contact)
        .join(Conversation, Conversation.id == BotDecision.conversation_id)
        .join(Contact, Contact.id == Conversation.contact_id)
        .where(*where)
        .order_by(BotDecision.id.desc())
        .limit(DECISIONS_KEPT)
    ).all()
    titles = {faq_id: title for faq_id, title in db.execute(select(BotFaq.id, BotFaq.title))}
    return [
        BotDecisionOut(
            id=d.id, conversation_id=d.conversation_id, contact=ContactOut.model_validate(contact), text=d.text, intent=d.intent,
            source=d.source, confidence=d.confidence, reason=d.reason, faq_title=titles.get(d.faq_id),
            ai_provider=d.ai_provider, ai_model=d.ai_model, ai_tokens_in=d.ai_tokens_in, ai_tokens_out=d.ai_tokens_out,
            corrected_to=d.corrected_to, created_at=d.created_at,
        )
        for d, contact in rows
    ]


def teach(db: Session, text: str, data: BotCorrectionIn, *, scope: str, seen_by: tuple[str, ...]) -> None:
    """Suma el texto a la intención correcta. `seen_by`: alcances que ve esa conversación, para que nada le gane."""
    text, normalized = _phrase_text(text)
    rows = db.scalars(select(BotPhrase).where(BotPhrase.normalized == normalized, BotPhrase.scope.in_(seen_by))).all()
    if data.intent == FAQ:
        if data.faq_id is None:
            raise _invalid("Elegí qué pregunta frecuente corresponde")
        faq = _faq_or_404(db, data.faq_id)
        faq.examples = _clean_examples([*faq.examples, text])
        for row in rows:  # si no, seguiría ganando la intención anterior
            db.delete(row)
        return
    for faq in db.scalars(select(BotFaq).where(BotFaq.scope.in_(seen_by))):
        kept = [e for e in faq.examples if normalize(e) != normalized]
        if len(kept) != len(faq.examples):
            faq.examples = kept
    for row in rows:
        if row.scope != scope and row.scope != SCOPE_ALL:
            db.delete(row)
    db.flush()
    set_phrase(db, text, data.intent, scope)


@router.get("/decisions", response_model=list[BotDecisionOut])
def list_decisions(db: Session = Depends(get_db)):
    return _decisions(db)


@router.post("/decisions/{decision_id}/correct", response_model=BotDecisionOut)
def correct_decision(decision_id: int, data: BotCorrectionIn, db: Session = Depends(get_db)):
    """Agrega el mensaje a las frases de la intención correcta (o a los ejemplos de la pregunta frecuente)."""
    decision = db.get(BotDecision, decision_id)
    if decision is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ese registro ya no existe")
    kind = db.get(Conversation, decision.conversation_id).number.kind
    teach(db, decision.text, data, scope=SCOPE_ALL, seen_by=(SCOPE_ALL, kind))
    decision.corrected_to = data.intent
    db.commit()
    return _decisions(db, BotDecision.id == decision_id)[0]
