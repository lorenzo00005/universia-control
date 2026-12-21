from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user
from app.models import Conversation, Message, PipelineStage, User, WhatsAppNumber, utcnow
from app.schemas import ConversationOut, ConversationUpdate, MessageOut, NumberKind, SendMessageIn
from app.services import bot, media_store
from app.services.hub import hub
from app.services.ingest import message_event, record_message
from app.services.providers import ProviderError, get_provider

router = APIRouter(prefix="/conversations", tags=["conversations"])


def _get_conversation(db: Session, conversation_id: int) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversación no encontrada")
    return conversation


@router.get("", response_model=list[ConversationOut])
def list_conversations(
    number_id: int | None = None,
    stage_id: int | None = None,
    assigned_to: int | None = None,
    needs_attention: bool = False,
    status_filter: str | None = None,
    number_kind: NumberKind | None = None,
    limit: int = 100,
    offset: int = 0,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    query = select(Conversation).order_by(Conversation.last_message_at.desc().nullslast())
    if number_id is not None:
        query = query.where(Conversation.number_id == number_id)
    if stage_id is not None:
        query = query.where(Conversation.stage_id == stage_id)
    if assigned_to is not None:
        query = query.where(Conversation.assigned_to == assigned_to)
    if status_filter:
        query = query.where(Conversation.status == status_filter)
    if needs_attention:
        query = query.where(or_(Conversation.needs_human, Conversation.receipt_pending))
    if number_kind is not None:
        query = query.where(
            Conversation.number_id.in_(select(WhatsAppNumber.id).where(WhatsAppNumber.kind == number_kind))
        )
    return db.scalars(query.limit(min(limit, 200)).offset(offset)).unique().all()


@router.get("/{conversation_id}/messages", response_model=list[MessageOut])
def list_messages(
    conversation_id: int,
    limit: int = 100,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    _get_conversation(db, conversation_id)
    rows = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(min(limit, 500))
    ).all()
    return list(reversed(rows))


@router.get("/{conversation_id}/messages/{message_id}/media")
def message_media(
    conversation_id: int,
    message_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Imagen o archivo adjunto de un mensaje (pide sesión: no queda en una URL pública)."""
    message = db.get(Message, message_id)
    if message is None or message.conversation_id != conversation_id or not message.has_media:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Adjunto no encontrado")
    path = media_store.ensure_file(db, message)
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "El adjunto ya no está disponible en WhatsApp")
    mime = message.media_mimetype or "application/octet-stream"
    inline = media_store.is_inline(mime)
    return FileResponse(
        path,
        media_type=mime if inline else "application/octet-stream",
        filename=None if inline else path.name,
        headers={
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.patch("/{conversation_id}", response_model=ConversationOut)
def update_conversation(
    conversation_id: int,
    data: ConversationUpdate,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    conversation = _get_conversation(db, conversation_id)
    changes = data.model_dump(exclude_unset=True)
    if "stage_id" in changes and changes["stage_id"] is not None:
        if db.get(PipelineStage, changes["stage_id"]) is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Etapa inexistente")
    if "assigned_to" in changes and changes["assigned_to"] is not None:
        if db.get(User, changes["assigned_to"]) is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Usuario inexistente")
    was_won = bot.is_won_stage(db, conversation.stage_id)
    for field, value in changes.items():
        setattr(conversation, field, value)
    if not was_won and bot.is_won_stage(db, conversation.stage_id):
        bot.on_sale(db, conversation)  # venta marcada arrastrando a "Ganado"
    if changes.get("status") == "closed":
        bot.clear_attention(db, conversation)
    db.commit()
    out = ConversationOut.model_validate(conversation)
    background.add_task(hub.broadcast, {"type": "conversation", "conversation": out.model_dump(mode="json")})
    return out


def _publish(background: BackgroundTasks, conversation: Conversation) -> ConversationOut:
    background.add_task(hub.broadcast, bot.conversation_event(conversation))
    return ConversationOut.model_validate(conversation)


@router.post("/{conversation_id}/bot/reactivate", response_model=ConversationOut)
def reactivate_bot(
    conversation_id: int,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    conversation = _get_conversation(db, conversation_id)
    bot.reactivate(db, conversation)
    db.commit()
    return _publish(background, conversation)


@router.post("/{conversation_id}/attended", response_model=ConversationOut)
def mark_attended(
    conversation_id: int,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Saca los avisos de "Comprobante" y "Necesita humano" sin marcar una venta."""
    conversation = _get_conversation(db, conversation_id)
    bot.clear_attention(db, conversation)
    db.commit()
    return _publish(background, conversation)


@router.post("/{conversation_id}/read", status_code=status.HTTP_204_NO_CONTENT)
def mark_read(conversation_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    conversation = _get_conversation(db, conversation_id)
    conversation.unread_count = 0
    db.commit()


@router.post("/{conversation_id}/messages", response_model=MessageOut, status_code=status.HTTP_201_CREATED)
def send_message(
    conversation_id: int,
    data: SendMessageIn,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    conversation = _get_conversation(db, conversation_id)
    number = conversation.number
    if number.status != "WORKING":
        raise HTTPException(status.HTTP_409_CONFLICT, f"El número no está conectado ({number.status})")

    # Antes de mandar, para que el bot no conteste al mismo tiempo que el operador
    bot.lock_conversation(db, conversation.id)
    bot.operator_wrote(db, conversation)
    db.commit()

    try:
        external_id = get_provider(number).send_text(
            number.session_name, conversation.contact.chat_id, data.text
        )
    except ProviderError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

    message, _ = record_message(
        db,
        conversation,
        external_id=external_id,
        direction="out",
        body=data.text,
        has_media=False,
        created_at=utcnow(),
        sent_by=user.id,
    )
    if conversation.assigned_to is None:
        conversation.assigned_to = user.id
    db.commit()
    background.add_task(hub.broadcast, message_event(conversation, message))
    return message
