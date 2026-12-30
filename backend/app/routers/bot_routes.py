"""Configuración del bot de atención (solo administradores)."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import require_admin
from app.models import BotOutbox, BotShift, Conversation, utcnow
from app.schemas import BotAiOut, BotOut, BotQueueItem, BotShiftIn, BotUpdate, ContactOut
from app.services import bot_ai_client
from app.services.bot import bot_settings, burst_wait
from app.services.bot_shifts import bot_zone, covers, current_shift
from app.services.bot_worker import max_concurrent

router = APIRouter(prefix="/bot", tags=["bot"], dependencies=[Depends(require_admin)])

QUEUE_LIMIT = 100


@router.get("", response_model=BotOut)
def get_bot(db: Session = Depends(get_db)):
    config = bot_settings(db)
    shift = current_shift(db, utcnow())
    queue = db.execute(
        select(BotOutbox, Conversation)
        .join(Conversation, Conversation.id == BotOutbox.conversation_id)
        .where(BotOutbox.status.in_(("pending", "typing", "sending")))
        .order_by(BotOutbox.not_before, BotOutbox.id)
        .limit(QUEUE_LIMIT)
    ).unique().all()
    return BotOut(
        enabled=config.enabled,
        send_done=config.send_done,
        burst_wait=burst_wait(config),
        max_concurrent=max_concurrent(),
        timezone=bot_zone().key,
        ai=BotAiOut(
            **bot_ai_client.status(), learning=get_settings().bot_learning_use_ai,
            **{f"{k}_today": v for k, v in bot_ai_client.usage_today(db).items()},
        ),
        shifts=[BotShiftIn.model_validate(s) for s in db.scalars(select(BotShift).order_by(BotShift.id))],
        current_shift=shift.name if shift else None,
        queue=[
            BotQueueItem(
                id=item.id,
                conversation_id=item.conversation_id,
                contact=ContactOut.model_validate(conversation.contact),
                number_id=conversation.number_id,
                kind=item.kind,
                status=item.status,
                not_before=item.not_before,
            )
            for item, conversation in queue
        ],
    )


@router.patch("", response_model=BotOut)
def update_bot(data: BotUpdate, db: Session = Depends(get_db)):
    config = bot_settings(db)
    for field, value in data.model_dump(exclude_unset=True, exclude_none=True).items():
        setattr(config, field, value)
    db.commit()
    return get_bot(db)


@router.put("/shifts", response_model=BotOut)
def save_shifts(shifts: list[BotShiftIn], db: Session = Depends(get_db)):
    """Reemplaza la tabla de turnos. Puede quedar un hueco (ahí atiende una persona), pero no superponerse."""
    if not 1 <= len(shifts) <= 12:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Tiene que haber entre 1 y 12 turnos")
    for shift in shifts:
        if shift.start == shift.end:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"El turno {shift.name} empieza y termina a la misma hora"
            )
    for minute in range(24 * 60):
        names = [s.name for s in shifts if covers(s.start, s.end, minute)]
        if len(names) > 1:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Se superponen los turnos {names[0]} y {names[1]}")
    db.execute(delete(BotShift))
    for shift in shifts:
        db.add(BotShift(name=shift.name.strip(), start=shift.start, end=shift.end, alias=shift.alias.strip()))
        db.flush()
    db.commit()
    return get_bot(db)
