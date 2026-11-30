from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import load_user
from app.errors import BusinessError
from app.routers.pages import guest_redirect, render
from app.services.messages import (
    conversation_public,
    get_conversation,
    item_image,
    item_title,
    item_url,
    list_conversations,
    list_messages,
    message_public,
    open_or_create_for_listing,
    open_or_create_for_lot,
    other_user,
    send_message,
)
from app.web import enforce_csrf, read_body, redirect

router = APIRouter()


def _rows(db: Session, user):
    items = []
    for conversation in list_conversations(db, user):
        payload = conversation_public(db, conversation, user)
        payload["peer"] = other_user(conversation, user).display_name
        items.append(payload)
    return items


@router.get("/messages", include_in_schema=False)
def messages_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    return render(
        request,
        "messages.html",
        page_id="messages",
        user=user,
        conversations=_rows(db, user),
    )


@router.get("/messages/{conversation_id}", include_in_schema=False)
def message_thread(conversation_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    conversation = get_conversation(db, conversation_id, user)
    messages = list_messages(db, user, conversation.id, mark_read=True)
    return render(
        request,
        "message.html",
        page_id="message",
        user=user,
        conversation=conversation_public(db, conversation, user),
        messages=[message_public(row, user) for row in messages],
        peer=other_user(conversation, user),
        item_title=item_title(conversation),
        item_url=item_url(conversation),
        item_image=item_image(conversation),
        errors={},
        draft="",
    )


@router.post("/messages/{conversation_id}", include_in_schema=False)
async def message_send(conversation_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    data, _files = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        send_message(db, user, conversation_id, data.get("text"))
    except BusinessError as exc:
        if exc.status_code == 422:
            conversation = get_conversation(db, conversation_id, user)
            messages = list_messages(db, user, conversation.id, mark_read=False)
            return render(
                request,
                "message.html",
                exc.status_code,
                page_id="message",
                user=user,
                conversation=conversation_public(db, conversation, user),
                messages=[message_public(row, user) for row in messages],
                peer=other_user(conversation, user),
                item_title=item_title(conversation),
                item_url=item_url(conversation),
                item_image=item_image(conversation),
                errors=exc.fields,
                draft=str(data.get("text") or ""),
            )
        return render(
            request,
            "error.html",
            exc.status_code,
            page_id="error",
            user=user,
            code=exc.status_code,
            message=exc.detail,
        )
    return redirect(request, f"/messages/{conversation_id}")


@router.post("/listings/{listing_id}/contact", include_in_schema=False)
async def listing_contact(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    if user is None:
        return redirect(request, f"/login?next=/listings/{listing_id}")
    data, _files = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        conversation, _created = open_or_create_for_listing(db, user, listing_id)
    except BusinessError as exc:
        return render(
            request,
            "error.html",
            exc.status_code,
            page_id="error",
            user=user,
            code=exc.status_code,
            message=exc.detail,
        )
    return redirect(request, f"/messages/{conversation.id}")


@router.post("/lots/{lot_id}/contact", include_in_schema=False)
async def lot_contact(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    if user is None:
        return redirect(request, f"/login?next=/lots/{lot_id}")
    data, _files = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        conversation, _created = open_or_create_for_lot(db, user, lot_id)
    except BusinessError as exc:
        return render(
            request,
            "error.html",
            exc.status_code,
            page_id="error",
            user=user,
            code=exc.status_code,
            message=exc.detail,
        )
    return redirect(request, f"/messages/{conversation.id}")
