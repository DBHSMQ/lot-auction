from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app import clock, texts
from app.constants import MESSAGE_MAX
from app.errors import BusinessError, validation_error
from app.models import Conversation, Listing, Lot, Message, User
from app.present import avatar_url, stored_url


def _clean_text(raw: object) -> str:
    if raw is None:
        raise validation_error({"text": texts.MESSAGE_EMPTY})
    text = str(raw).strip()
    if not text:
        raise validation_error({"text": texts.MESSAGE_EMPTY})
    if len(text) > MESSAGE_MAX:
        raise validation_error({"text": texts.MESSAGE_TOO_LONG})
    return text


def _ensure_can_send(user: User) -> None:
    if user.is_blocked:
        raise BusinessError(403, "user_blocked", texts.MESSAGE_BLOCKED)


def unread_count(db: Session, user: User) -> int:
    return (
        db.query(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .filter(
            Message.sender_id != user.id,
            Message.read_at.is_(None),
            or_(Conversation.buyer_id == user.id, Conversation.seller_id == user.id),
        )
        .count()
    )


def _participant(conversation: Conversation, user: User) -> None:
    if user.id not in {conversation.buyer_id, conversation.seller_id}:
        raise BusinessError(403, "forbidden", texts.FORBIDDEN)


def get_conversation(db: Session, conversation_id: int, user: User) -> Conversation:
    conversation = (
        db.query(Conversation)
        .options(
            joinedload(Conversation.buyer),
            joinedload(Conversation.seller),
            joinedload(Conversation.listing).joinedload(Listing.images),
            joinedload(Conversation.lot).joinedload(Lot.image),
        )
        .filter(Conversation.id == conversation_id)
        .one_or_none()
    )
    if conversation is None:
        raise BusinessError(404, "not_found", texts.CONVERSATION_NOT_FOUND)
    _participant(conversation, user)
    return conversation


def list_conversations(db: Session, user: User) -> list[Conversation]:
    return (
        db.query(Conversation)
        .options(
            joinedload(Conversation.buyer),
            joinedload(Conversation.seller),
            joinedload(Conversation.listing).joinedload(Listing.images),
            joinedload(Conversation.lot).joinedload(Lot.image),
        )
        .filter(or_(Conversation.buyer_id == user.id, Conversation.seller_id == user.id))
        .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
        .all()
    )


def open_or_create_for_listing(db: Session, user: User, listing_id: int) -> tuple[Conversation, bool]:
    _ensure_can_send(user)
    listing = db.get(Listing, listing_id)
    if listing is None:
        raise BusinessError(404, "not_found", texts.LISTING_NOT_FOUND)
    if listing.owner_id == user.id:
        raise BusinessError(400, "message_own_item", texts.MESSAGE_OWN)
    existing = (
        db.query(Conversation)
        .filter(Conversation.listing_id == listing.id, Conversation.buyer_id == user.id)
        .one_or_none()
    )
    if existing is not None:
        return get_conversation(db, existing.id, user), False
    if user.id == listing.owner_id:
        raise BusinessError(400, "message_own_item", texts.MESSAGE_OWN)
    moment = clock.now()
    conversation = Conversation(
        listing_id=listing.id,
        lot_id=None,
        buyer_id=user.id,
        seller_id=listing.owner_id,
        created_at=moment,
        updated_at=moment,
    )
    db.add(conversation)
    db.commit()
    return get_conversation(db, conversation.id, user), True


def open_or_create_for_lot(db: Session, user: User, lot_id: int) -> tuple[Conversation, bool]:
    _ensure_can_send(user)
    lot = db.get(Lot, lot_id)
    if lot is None:
        raise BusinessError(404, "not_found", texts.LOT_NOT_FOUND)
    if lot.owner_id == user.id:
        raise BusinessError(400, "message_own_item", texts.MESSAGE_OWN)
    existing = (
        db.query(Conversation)
        .filter(Conversation.lot_id == lot.id, Conversation.buyer_id == user.id)
        .one_or_none()
    )
    if existing is not None:
        return get_conversation(db, existing.id, user), False
    moment = clock.now()
    conversation = Conversation(
        listing_id=None,
        lot_id=lot.id,
        buyer_id=user.id,
        seller_id=lot.owner_id,
        created_at=moment,
        updated_at=moment,
    )
    db.add(conversation)
    db.commit()
    return get_conversation(db, conversation.id, user), True


def list_messages(db: Session, user: User, conversation_id: int, *, mark_read: bool) -> list[Message]:
    conversation = get_conversation(db, conversation_id, user)
    if mark_read:
        moment = clock.now()
        pending = (
            db.query(Message)
            .filter(
                Message.conversation_id == conversation.id,
                Message.sender_id != user.id,
                Message.read_at.is_(None),
            )
            .all()
        )
        for row in pending:
            row.read_at = moment
        if pending:
            db.commit()
    return (
        db.query(Message)
        .options(joinedload(Message.sender))
        .filter(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.asc(), Message.id.asc())
        .all()
    )


def send_message(db: Session, user: User, conversation_id: int, raw_text: object) -> Message:
    _ensure_can_send(user)
    conversation = get_conversation(db, conversation_id, user)
    body = _clean_text(raw_text)
    moment = clock.now()
    message = Message(
        conversation_id=conversation.id,
        sender_id=user.id,
        body=body,
        created_at=moment,
        read_at=None,
    )
    conversation.updated_at = moment
    db.add(message)
    db.commit()
    db.refresh(message)
    message.sender = user
    return message


def last_message(db: Session, conversation: Conversation) -> Message | None:
    return (
        db.query(Message)
        .filter(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.desc(), Message.id.desc())
        .first()
    )


def conversation_unread(db: Session, conversation: Conversation, user: User) -> int:
    return (
        db.query(Message)
        .filter(
            Message.conversation_id == conversation.id,
            Message.sender_id != user.id,
            Message.read_at.is_(None),
        )
        .count()
    )


def other_user(conversation: Conversation, user: User) -> User:
    return conversation.seller if user.id == conversation.buyer_id else conversation.buyer


def item_title(conversation: Conversation) -> str:
    if conversation.listing is not None:
        return conversation.listing.title
    if conversation.lot is not None:
        return conversation.lot.title
    return "Объявление"


def item_url(conversation: Conversation) -> str:
    if conversation.listing_id:
        return f"/listings/{conversation.listing_id}"
    return f"/lots/{conversation.lot_id}"


def item_image(conversation: Conversation) -> str | None:
    if conversation.listing is not None and conversation.listing.images:
        image = sorted(conversation.listing.images, key=lambda row: (row.position, row.id))[0]
        return stored_url(image.stored_name)
    if conversation.lot is not None and conversation.lot.image is not None:
        return stored_url(conversation.lot.image.stored_name)
    return None


def conversation_public(db: Session, conversation: Conversation, user: User) -> dict:
    from app.formatting import format_dt, isoformat

    last = last_message(db, conversation)
    peer = other_user(conversation, user)
    return {
        "id": conversation.id,
        "listing_id": conversation.listing_id,
        "lot_id": conversation.lot_id,
        "buyer_id": conversation.buyer_id,
        "seller_id": conversation.seller_id,
        "item_title": item_title(conversation),
        "item_url": item_url(conversation),
        "image_url": item_image(conversation),
        "other_user_id": peer.id,
        "other_user_name": peer.display_name,
        "other_user_avatar_url": avatar_url(peer),
        "last_text": None if last is None else last.body,
        "last_at": None if last is None else isoformat(last.created_at),
        "last_at_display": None if last is None else format_dt(last.created_at),
        "unread": conversation_unread(db, conversation, user),
        "updated_at": isoformat(conversation.updated_at),
    }


def message_public(message: Message, viewer: User) -> dict:
    from app.formatting import format_dt, isoformat

    return {
        "id": message.id,
        "conversation_id": message.conversation_id,
        "sender_id": message.sender_id,
        "sender_name": message.sender.display_name,
        "sender_avatar_url": avatar_url(message.sender),
        "text": message.body,
        "created_at": isoformat(message.created_at),
        "created_at_display": format_dt(message.created_at),
        "read_at": None if message.read_at is None else isoformat(message.read_at),
        "is_mine": message.sender_id == viewer.id,
    }
