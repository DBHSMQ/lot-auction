from app import clock
from app.formatting import format_dt, format_money, format_remaining, isoformat, seconds_left
from app.models import Bid, Category, Listing, ListingCategory, Lot, User

CONDITION_LABELS = {"new": "Новое", "used": "Б/у"}
LISTING_STATUS_LABELS = {"active": "Активно", "sold": "Продано", "archived": "В архиве"}


def avatar_url(user: User) -> str | None:
    if not user.avatar_content_type:
        return None
    return f"/users/{user.id}/avatar"


def user_public(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "contact_email": user.contact_email,
        "phone": user.phone,
        "display_name": user.display_name,
        "role": user.role,
        "is_blocked": user.is_blocked,
        "avatar_url": avatar_url(user),
        "created_at": isoformat(user.created_at),
    }


def category_public(category: Category) -> dict:
    return {
        "id": category.id,
        "name": category.name,
        "slug": category.slug,
        "is_active": category.is_active,
    }


def bid_public(bid: Bid, viewer: User | None) -> dict:
    return {
        "id": bid.id,
        "lot_id": bid.lot_id,
        "user_id": bid.user_id,
        "bidder_name": bid.user.display_name,
        "amount": bid.amount,
        "amount_display": format_money(bid.amount),
        "created_at": isoformat(bid.created_at),
        "created_at_display": format_dt(bid.created_at),
        "is_mine": bool(viewer and viewer.id == bid.user_id),
    }


def lot_public(
    lot: Lot,
    viewer: User | None,
    watching: set[int],
    leader: Bid | None = None,
) -> dict:
    moment = clock.now()
    left = 0 if lot.status != "active" else seconds_left(lot.ends_at, moment)
    minimum = lot.current_price + lot.bid_step
    return {
        "id": lot.id,
        "title": lot.title,
        "description": lot.description,
        "category_id": lot.category_id,
        "category_name": lot.category.name,
        "category_slug": lot.category.slug,
        "owner_id": lot.owner_id,
        "owner_name": lot.owner.display_name,
        "owner_avatar_url": avatar_url(lot.owner),
        "start_price": lot.start_price,
        "bid_step": lot.bid_step,
        "current_price": lot.current_price,
        "min_bid": minimum,
        "current_price_display": format_money(lot.current_price),
        "min_bid_display": format_money(minimum),
        "start_price_display": format_money(lot.start_price),
        "bid_step_display": format_money(lot.bid_step),
        "bids_count": lot.bids_count,
        "duration_hours": lot.duration_hours,
        "status": lot.status,
        "status_label": "Идут торги" if lot.status == "active" else "Завершён",
        "ends_at": isoformat(lot.ends_at),
        "ends_at_display": format_dt(lot.ends_at),
        "created_at": isoformat(lot.created_at),
        "seconds_left": left,
        "remaining_label": "Завершён" if lot.status != "active" else format_remaining(left),
        "image_url": stored_url(lot.image.stored_name) if lot.image else None,
        "is_mine": bool(viewer and viewer.id == lot.owner_id),
        "watching": lot.id in watching,
        "price_label": "Стартовая цена" if lot.bids_count == 0 else "Текущая цена",
        "leader_name": None if leader is None else leader.user.display_name,
        "leader_id": None if leader is None else leader.user_id,
    }


def listing_category_public(category: ListingCategory) -> dict:
    return {
        "id": category.id,
        "parent_id": category.parent_id,
        "name": category.name,
        "slug": category.slug,
        "is_active": category.is_active,
        "sort_order": category.sort_order,
    }


def seller_public(user: User, viewer: User | None) -> dict:
    show_contacts = viewer is not None and not user.is_blocked
    public_email = user.contact_email or user.email
    return {
        "id": user.id,
        "display_name": user.display_name,
        "email": public_email if show_contacts else None,
        "phone": user.phone if show_contacts else None,
        "is_blocked": user.is_blocked,
        "avatar_url": avatar_url(user),
        "created_at": isoformat(user.created_at),
        "created_at_display": format_dt(user.created_at),
        "profile_url": f"/users/{user.id}",
    }


def stored_url(name: str | None) -> str | None:
    if not name:
        return None
    if name.startswith("seed/"):
        return f"/static/{name}"
    return f"/media/{name}"


def listing_public(listing: Listing, viewer: User | None, favorited: set[int]) -> dict:
    images = sorted(listing.images, key=lambda image: (image.position, image.id))
    urls = [stored_url(image.stored_name) for image in images]
    parent = listing.category.parent
    return {
        "id": listing.id,
        "title": listing.title,
        "description": listing.description,
        "price": listing.price,
        "price_display": format_money(listing.price),
        "city": listing.city,
        "condition": listing.condition,
        "condition_label": CONDITION_LABELS.get(listing.condition, listing.condition),
        "status": listing.status,
        "status_label": LISTING_STATUS_LABELS.get(listing.status, listing.status),
        "category_id": listing.category_id,
        "category_name": listing.category.name,
        "category_slug": listing.category.slug,
        "parent_id": None if parent is None else parent.id,
        "parent_name": None if parent is None else parent.name,
        "parent_slug": None if parent is None else parent.slug,
        "owner_id": listing.owner_id,
        "owner_name": listing.owner.display_name,
        "seller": seller_public(listing.owner, viewer),
        "image_url": urls[0] if urls else None,
        "image_urls": urls,
        "image_ids": [image.id for image in images],
        "photos_count": len(urls),
        "created_at": isoformat(listing.created_at),
        "created_at_display": format_dt(listing.created_at),
        "is_mine": bool(viewer and viewer.id == listing.owner_id),
        "favorited": listing.id in favorited,
    }
