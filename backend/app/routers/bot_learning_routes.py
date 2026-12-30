"""Pestaña Bot → Aprendizaje (solo administradores). Aprobar una sugerencia es lo único que cambia al bot."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_admin
from app.models import BotShadowLog, BotSuggestion, BotTimingStat, User, utcnow
from app.routers.bot_training_routes import add_faq, set_phrase, teach
from app.schemas import (
    BotCorrectionIn,
    BotFaqIn,
    ContactOut,
    DisagreementOut,
    HistoryIn,
    ImprovePreview,
    LearningJobOut,
    LearningOut,
    LearningUpdate,
    NumberKind,
    SuggestionApprove,
    SuggestionOut,
)
from app.services import bot_ai_client, bot_learning, bot_suggestions, bot_timing
from app.services.bot import bot_settings
from app.services.bot_brain import SCOPE_ALL
from app.services.bot_privacy import has_masked_data, without_placeholders
from app.services.bot_rules import FAQ

router = APIRouter(prefix="/bot/learning", tags=["bot"], dependencies=[Depends(require_admin)])

RUNNING = "corriendo"


def _invalid(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


@router.get("", response_model=LearningOut)
def get_learning(days: int = Query(default=30, ge=1, le=730), db: Session = Depends(get_db)):
    config = bot_settings(db)
    since = utcnow() - timedelta(days=days)
    jobs = {k: bot_learning.job(db, k) for k in (bot_learning.HISTORY, bot_suggestions.AI_JOB)}
    return LearningOut(
        enabled=config.learning_enabled,
        learn_from=config.learn_from,
        ads=bot_learning.ads_data(db),
        retention_days=config.learning_retention_days,
        ready_percent=config.ready_percent,
        ready_conversations=config.ready_conversations,
        use_real_timing=config.use_real_timing,
        min_samples=bot_timing.MIN_SAMPLES,
        ai_enabled=bot_learning.ai_enabled(),
        pending=bot_suggestions.pending_count(db),
        cards=[bot_learning.card(db, kind, since) for kind in bot_learning.KINDS],
        timing=db.scalars(select(BotTimingStat).order_by(BotTimingStat.number_kind.desc(), BotTimingStat.id)).all(),
        history=jobs[bot_learning.HISTORY],
        improve=jobs[bot_suggestions.AI_JOB],
    )


@router.patch("", response_model=LearningOut)
def update_learning(data: LearningUpdate, db: Session = Depends(get_db)):
    config = bot_settings(db)
    names = {"enabled": "learning_enabled", "retention_days": "learning_retention_days"}
    for field, value in data.model_dump(exclude_unset=True, exclude_none=True).items():
        setattr(config, names.get(field, field), value)
    db.commit()
    return get_learning(30, db)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_learning(db: Session = Depends(get_db)):
    bot_learning.wipe(db)


@router.delete("/publicidad", status_code=status.HTTP_204_NO_CONTENT)
def delete_ads_learning(db: Session = Depends(get_db)):
    """Borra solo lo aprendido de números de publicidad. Lo aprobado y lo rechazado queda."""
    bot_learning.wipe_ads(db)


@router.get("/pending")
def count_pending(db: Session = Depends(get_db)) -> dict:
    """Lo que se avisa en la pestaña Bot desde cualquier pantalla."""
    return {"count": bot_suggestions.pending_count(db), "ai_error": bot_ai_client.status()["error"]}


# ---------- sugerencias ----------


@router.get("/suggestions", response_model=list[SuggestionOut])
def list_suggestions(kind: NumberKind | None = None, singles: bool = False, db: Session = Depends(get_db)):
    query = select(BotSuggestion).where(bot_suggestions.visible(singles))
    if kind:
        query = query.where(BotSuggestion.scope == kind)
    return db.scalars(query.order_by(BotSuggestion.support.desc(), BotSuggestion.id).limit(200)).all()


def _pending_or_404(db: Session, suggestion_id: int) -> BotSuggestion:
    row = db.scalar(select(BotSuggestion).where(BotSuggestion.id == suggestion_id).with_for_update())
    if row is None or row.merged_into is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Esa sugerencia ya no existe")
    if row.status != bot_suggestions.PENDING:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Esa sugerencia ya está {row.status}")
    return row


@router.post("/suggestions/{suggestion_id}/approve", status_code=status.HTTP_204_NO_CONTENT)
def approve(
    suggestion_id: int, data: SuggestionApprove, db: Session = Depends(get_db), user: User = Depends(require_admin)
):
    """Agrega la frase o la pregunta frecuente a las listas del bot, con las correcciones que haya hecho el administrador."""
    row = _pending_or_404(db, suggestion_id)
    edits = data.model_dump(exclude_unset=True, exclude_none=True)
    scope = edits.pop("scope", row.scope)
    content = {**row.content, **{k: v for k, v in edits.items() if k in row.content}}
    if row.type == bot_suggestions.PHRASE:
        set_phrase(db, content["phrase"], row.intent, scope)
    else:
        if has_masked_data(content["answer"]):
            raise _invalid("La respuesta tiene datos tapados, como [alias] o [número]: editala antes de aprobar")
        title, answer = content["title"].strip(), content["answer"].strip()
        if not title or not answer:
            raise _invalid("La pregunta frecuente necesita título y respuesta")
        add_faq(db, BotFaqIn(title=title, examples=content["examples"], answer=answer, scope=scope))
    bot_suggestions.decide(db, row, bot_suggestions.APPROVED, user.id, {**content, "scope": scope})
    db.commit()


@router.post("/suggestions/{suggestion_id}/reject", status_code=status.HTTP_204_NO_CONTENT)
def reject(suggestion_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    bot_suggestions.decide(db, _pending_or_404(db, suggestion_id), bot_suggestions.REJECTED, user.id)
    db.commit()


@router.get("/improve", response_model=ImprovePreview)
def preview_improve(db: Session = Depends(get_db)):
    """Cuánto se mandaría a la IA y cuánto saldría, sin mandar nada."""
    return bot_suggestions.preview(db)


@router.post("/improve", response_model=LearningJobOut, status_code=status.HTTP_202_ACCEPTED)
def start_improve(db: Session = Depends(get_db)):
    if not bot_learning.ai_enabled():
        raise _invalid("La IA no está disponible para el aprendizaje: revisá BOT_AI_PROVIDER, la clave y BOT_LEARNING_USE_AI en el .env")
    job = bot_learning.job(db, bot_suggestions.AI_JOB)
    if job and job.status == RUNNING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya hay un pedido a la IA en curso")
    return bot_suggestions.request_improve(db)


# ---------- desacuerdos ----------


def _disagreements(rows) -> list[DisagreementOut]:
    return [
        DisagreementOut(
            id=log.id, conversation_id=log.conversation_id, contact=ContactOut.model_validate(contact), number_kind=log.number_kind,
            text=log.text, intent=log.intent, would_reply=log.would_reply, response=observation.response,
            gave_alias=observation.gave_alias, corrected_to=log.corrected_to, created_at=log.created_at,
        )
        for log, observation, contact in rows
    ]


@router.get("/disagreements", response_model=list[DisagreementOut])
def list_disagreements(
    kind: NumberKind | None = None, days: int = Query(default=30, ge=1, le=730), db: Session = Depends(get_db)
):
    return _disagreements(bot_learning.disagreements(db, kind, utcnow() - timedelta(days=days)))


@router.post("/logs/{log_id}/correct", response_model=DisagreementOut)
def correct_log(log_id: int, data: BotCorrectionIn, db: Session = Depends(get_db)):
    """Como "Corregir" del registro de decisiones, pero solo para el tipo de número donde pasó."""
    log = db.get(BotShadowLog, log_id)
    rows = bot_learning.disagreements(db, None, None, only=log_id)
    if log is None or not rows:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ese registro ya no existe")
    # Una pregunta frecuente compite con las frases generales; una frase propia de este tipo ya tiene prioridad
    seen_by = (SCOPE_ALL, log.number_kind) if data.intent == FAQ else (log.number_kind,)
    teach(db, without_placeholders(log.text), data, scope=log.number_kind, seen_by=seen_by)
    log.corrected_to = data.intent
    db.commit()
    return _disagreements(rows)[0]


# ---------- historial ----------


@router.post("/history", response_model=LearningJobOut, status_code=status.HTTP_202_ACCEPTED)
def start_history(data: HistoryIn, db: Session = Depends(get_db)):
    job = bot_learning.job(db, bot_learning.HISTORY)
    if job and job.status == RUNNING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya se está analizando el historial")
    return bot_learning.start_history(db, data.days)


def _switch_history(db: Session, allowed: tuple[str, ...], to: str) -> LearningJobOut:
    job = bot_learning.job(db, bot_learning.HISTORY)
    if job is None or job.status not in allowed:
        raise HTTPException(status.HTTP_409_CONFLICT, "No hay un análisis para eso")
    job.status, job.error = to, None
    db.commit()
    return LearningJobOut.model_validate(job)


@router.post("/history/pause", response_model=LearningJobOut)
def pause_history(db: Session = Depends(get_db)):
    return _switch_history(db, (RUNNING,), "pausado")


@router.post("/history/resume", response_model=LearningJobOut)
def resume_history(db: Session = Depends(get_db)):
    return _switch_history(db, ("pausado", "error"), RUNNING)
