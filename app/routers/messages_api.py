from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_user
from app.errors import validation_error
from app.texts import VALIDATION
from app.validators import parse_int
from app.services.messages import (
    conversation_public,
    get_conversation,
    list_conversations,
    list_messages,
    message_public,
    open_or_create_for_listing,
    open_or_create_for_lot,
    send_message,
    unread_count,
)
from app.web import enforce_csrf, read_body

router = APIRouter()


@router.get("/conversations", tags=["messages"], summary="Список переписок")
def api_conversations(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    return {"items": [conversation_public(db, row, user) for row in list_conversations(db, user)]}


@router.get("/conversations/unread", tags=["messages"], summary="Число непрочитанных сообщений")
def api_unread(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    return {"unread": unread_count(db, user)}


@router.post("/conversations", tags=["messages"], summary="Открыть или создать переписку по объявлению или лоту")
async def api_open_conversation(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    has_listing = data.get("listing_id") not in (None, "")
    has_lot = data.get("lot_id") not in (None, "")
    if has_listing == has_lot:
        raise validation_error({"item": "Укажите объявление или лот" if not has_listing else VALIDATION})
    if has_listing:
        listing_id, error = parse_int(data.get("listing_id"))
        if error or listing_id is None:
            raise validation_error({"listing_id": error or VALIDATION})
        conversation, created = open_or_create_for_listing(db, user, listing_id)
    else:
        lot_id, error = parse_int(data.get("lot_id"))
        if error or lot_id is None:
            raise validation_error({"lot_id": error or VALIDATION})
        conversation, created = open_or_create_for_lot(db, user, lot_id)
    return {"created": created, "conversation": conversation_public(db, conversation, user)}


@router.get("/conversations/{conversation_id}", tags=["messages"], summary="Одна переписка")
def api_conversation(conversation_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    conversation = get_conversation(db, conversation_id, user)
    return conversation_public(db, conversation, user)


@router.get("/conversations/{conversation_id}/messages", tags=["messages"], summary="Сообщения переписки")
def api_messages(conversation_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    rows = list_messages(db, user, conversation_id, mark_read=True)
    return {"items": [message_public(row, user) for row in rows]}


@router.post("/conversations/{conversation_id}/messages", tags=["messages"], summary="Отправить сообщение")
async def api_send(conversation_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    message = send_message(db, user, conversation_id, data.get("text"))
    return message_public(message, user)
