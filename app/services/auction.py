from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import or_, update
from sqlalchemy.orm import Session, joinedload

from app import clock, texts
from app.config import get_settings
from app.constants import BIDS_LIST_LIMIT, PRICE_MAX, PRICE_MIN, STEP_MAX, STEP_MIN
from app.errors import BusinessError, validation_error
from app.formatting import as_utc, format_money
from app.models import Bid, Category, Lot, LotImage, User, WatchItem
from app.security import like_pattern, normalize_text
from app.services.images import remove_stored, write_image_bytes
from app.validators import (
    parse_int,
    validate_bid_amount,
    validate_description,
    validate_search,
    validate_title,
)

SORTS = {
    "newest": (Lot.created_at.desc(), Lot.id.desc()),
    "ending_soon": (Lot.ends_at.asc(), Lot.id.asc()),
    "price_asc": (Lot.current_price.asc(), Lot.id.asc()),
    "price_desc": (Lot.current_price.desc(), Lot.id.desc()),
    "most_bids": (Lot.bids_count.desc(), Lot.created_at.desc(), Lot.id.desc()),
}


@dataclass
class CatalogQuery:
    q: str
    category_id: int | None
    status: str
    sort: str
    page: int


def finalize_expired(db: Session) -> int:
    moment = clock.now()
    lots = db.query(Lot).filter(Lot.status == "active", Lot.ends_at <= moment).all()
    if not lots:
        return 0
    for lot in lots:
        lot.status = "finished"
        lot.updated_at = moment
    db.commit()
    return len(lots)


def parse_catalog_query(source: dict) -> CatalogQuery:
    text, error = validate_search(source.get("q"))
    if error:
        raise validation_error({"q": error})
    status = str(source.get("status") or "active").strip().lower()
    if status not in {"active", "finished", "all"}:
        status = "active"
    sort = str(source.get("sort") or "newest").strip().lower()
    if sort not in SORTS:
        sort = "newest"
    raw_page = source.get("page")
    page = 1
    if raw_page not in (None, ""):
        parsed, _parse_error = parse_int(raw_page)
        page = 1 if parsed is None or parsed < 1 else min(parsed, 10000)
    category_id = None
    raw_category = source.get("category")
    if raw_category not in (None, ""):
        parsed_category, parse_error = parse_int(raw_category)
        if parse_error or parsed_category is None or parsed_category < 1:
            raise validation_error({"category": texts.CATEGORY_REQUIRED})
        category_id = parsed_category
    return CatalogQuery(q=text, category_id=category_id, status=status, sort=sort, page=page)


def _filtered(db: Session, query: CatalogQuery):
    stmt = db.query(Lot)
    if query.status == "active":
        stmt = stmt.filter(Lot.status == "active")
    elif query.status == "finished":
        stmt = stmt.filter(Lot.status == "finished")
    if query.category_id is not None:
        stmt = stmt.filter(Lot.category_id == query.category_id)
    if query.q:
        pattern = like_pattern(query.q)
        stmt = stmt.filter(
            or_(
                Lot.title_norm.like(pattern, escape="\\"),
                Lot.description_norm.like(pattern, escape="\\"),
            )
        )
    return stmt


def search_lots(db: Session, query: CatalogQuery) -> tuple[list[Lot], int, int]:
    finalize_expired(db)
    page_size = get_settings().page_size
    stmt = _filtered(db, query)
    total = stmt.count()
    pages = 0 if total == 0 else (total + page_size - 1) // page_size
    items = (
        stmt.options(joinedload(Lot.owner), joinedload(Lot.category), joinedload(Lot.image))
        .order_by(*SORTS[query.sort])
        .offset((query.page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return items, total, pages


def get_lot(db: Session, lot_id: int) -> Lot:
    finalize_expired(db)
    lot = (
        db.query(Lot)
        .options(joinedload(Lot.owner), joinedload(Lot.category), joinedload(Lot.image))
        .filter(Lot.id == lot_id)
        .one_or_none()
    )
    if lot is None:
        raise BusinessError(404, "not_found", texts.LOT_NOT_FOUND)
    return lot


def list_bids(db: Session, lot_id: int, limit: int = BIDS_LIST_LIMIT) -> list[Bid]:
    return (
        db.query(Bid)
        .options(joinedload(Bid.user))
        .filter(Bid.lot_id == lot_id)
        .order_by(Bid.created_at.desc(), Bid.id.desc())
        .limit(limit)
        .all()
    )


def winning_bid(db: Session, lot: Lot) -> Bid | None:
    if lot.bids_count <= 0:
        return None
    return (
        db.query(Bid)
        .options(joinedload(Bid.user))
        .filter(Bid.lot_id == lot.id)
        .order_by(Bid.amount.desc(), Bid.created_at.asc(), Bid.id.asc())
        .first()
    )


def watching_ids(db: Session, user: User | None) -> set[int]:
    if user is None:
        return set()
    rows = db.query(WatchItem.lot_id).filter(WatchItem.user_id == user.id).all()
    return {row[0] for row in rows}


def active_categories(db: Session) -> list[Category]:
    return db.query(Category).filter(Category.is_active.is_(True)).order_by(Category.name.asc()).all()


def _category_for_create(db: Session, raw: object) -> tuple[Category | None, str | None]:
    category_id, error = parse_int(raw)
    if error or category_id is None:
        return None, texts.CATEGORY_REQUIRED
    category = db.get(Category, category_id)
    if category is None:
        return None, texts.CATEGORY_REQUIRED
    if not category.is_active:
        return None, texts.CATEGORY_INACTIVE
    return category, None


def _numbers(data: dict, *, need_duration: bool, existing: Lot | None = None) -> tuple[dict, dict[str, str]]:
    parsed: dict = {}
    fields: dict[str, str] = {}
    if existing is None or "start_price" in data:
        price, error = parse_int(data.get("start_price"))
        if error or price is None:
            fields["start_price"] = error or texts.INTEGER_REQUIRED
        elif not PRICE_MIN <= price <= PRICE_MAX:
            fields["start_price"] = texts.PRICE_RULES
        else:
            parsed["start_price"] = price
    if existing is None or "bid_step" in data:
        step, error = parse_int(data.get("bid_step"))
        if error or step is None:
            fields["bid_step"] = error or texts.INTEGER_REQUIRED
        elif not STEP_MIN <= step <= STEP_MAX:
            fields["bid_step"] = texts.STEP_RULES
        else:
            parsed["bid_step"] = step
    if need_duration and (existing is None or "duration_hours" in data):
        hours, error = parse_int(data.get("duration_hours"))
        if error or hours is None:
            fields["duration_hours"] = error or texts.DURATION_RULES
        elif not 1 <= hours <= 720:
            fields["duration_hours"] = texts.DURATION_RULES
        else:
            parsed["duration_hours"] = hours
    start = parsed.get("start_price", existing.start_price if existing else None)
    step = parsed.get("bid_step", existing.bid_step if existing else None)
    if "bid_step" not in fields and "start_price" not in fields and start is not None and step is not None and step > start:
        fields["bid_step"] = texts.STEP_GT_PRICE
    return parsed, fields


def create_lot(db: Session, user: User, data: dict, image: tuple[bytes, str] | None) -> Lot:
    fields: dict[str, str] = {}
    title, title_error = validate_title(data.get("title"))
    description, description_error = validate_description(data.get("description"))
    if title_error:
        fields["title"] = title_error
    if description_error:
        fields["description"] = description_error
    category, category_error = _category_for_create(db, data.get("category_id"))
    if category_error:
        fields["category_id"] = category_error
    numbers, number_errors = _numbers(data, need_duration=True)
    fields.update(number_errors)
    if fields:
        raise validation_error(fields)
    assert title and description and category
    moment = clock.now()
    hours = numbers["duration_hours"]
    lot = Lot(
        owner_id=user.id,
        category_id=category.id,
        title=title,
        title_norm=normalize_text(title),
        description=description,
        description_norm=normalize_text(description),
        start_price=numbers["start_price"],
        bid_step=numbers["bid_step"],
        current_price=numbers["start_price"],
        bids_count=0,
        duration_hours=hours,
        ends_at=moment + timedelta(hours=hours),
        status="active",
        created_at=moment,
        updated_at=moment,
    )
    db.add(lot)
    db.flush()
    if image:
        stored, size = write_image_bytes(image[0], image[1])
        db.add(
            LotImage(
                lot_id=lot.id,
                stored_name=stored,
                content_type=image[1],
                size_bytes=size,
                created_at=moment,
            )
        )
    db.commit()
    return get_lot(db, lot.id)


def update_lot(db: Session, user: User, lot_id: int, data: dict, image: tuple[bytes, str] | None) -> Lot:
    lot = get_lot(db, lot_id)
    if lot.owner_id != user.id:
        raise BusinessError(403, "forbidden", texts.FORBIDDEN)
    if lot.status != "active":
        raise BusinessError(409, "lot_finished", texts.LOT_FINISHED_EDIT)
    fields: dict[str, str] = {}
    changes: dict = {}
    if "title" in data:
        title, error = validate_title(data.get("title"))
        if error or title is None:
            fields["title"] = error or texts.TITLE_RULES
        else:
            changes["title"] = title
    if "description" in data:
        description, error = validate_description(data.get("description"))
        if error or description is None:
            fields["description"] = error or texts.DESCRIPTION_RULES
        else:
            changes["description"] = description
    if "category_id" in data:
        raw_category = data.get("category_id")
        category_id, error = parse_int(raw_category)
        if error or category_id is None:
            fields["category_id"] = texts.CATEGORY_REQUIRED
        else:
            category = db.get(Category, category_id)
            if category is None:
                fields["category_id"] = texts.CATEGORY_REQUIRED
            elif category.id != lot.category_id and not category.is_active:
                fields["category_id"] = texts.CATEGORY_INACTIVE
            else:
                changes["category_id"] = category.id
    numbers, number_errors = _numbers(data, need_duration=True, existing=lot)
    fields.update(number_errors)
    if fields:
        raise validation_error(fields)
    locked = ("start_price", "bid_step", "duration_hours")
    if lot.bids_count and any(key in numbers and numbers[key] != getattr(lot, key) for key in locked):
        raise BusinessError(409, "lot_has_bids", texts.LOT_HAS_BIDS_EDIT)
    if "title" in changes:
        lot.title = changes["title"]
        lot.title_norm = normalize_text(changes["title"])
    if "description" in changes:
        lot.description = changes["description"]
        lot.description_norm = normalize_text(changes["description"])
    if "category_id" in changes:
        lot.category_id = changes["category_id"]
    if "start_price" in numbers and numbers["start_price"] != lot.start_price:
        lot.start_price = numbers["start_price"]
        if lot.bids_count == 0:
            lot.current_price = numbers["start_price"]
    if "bid_step" in numbers:
        lot.bid_step = numbers["bid_step"]
    if "duration_hours" in numbers and numbers["duration_hours"] != lot.duration_hours:
        lot.duration_hours = numbers["duration_hours"]
        lot.ends_at = clock.now() + timedelta(hours=numbers["duration_hours"])
    if image:
        previous = lot.image.stored_name if lot.image else None
        stored, size = write_image_bytes(image[0], image[1])
        if lot.image:
            lot.image.stored_name = stored
            lot.image.content_type = image[1]
            lot.image.size_bytes = size
            lot.image.created_at = clock.now()
        else:
            db.add(
                LotImage(
                    lot_id=lot.id,
                    stored_name=stored,
                    content_type=image[1],
                    size_bytes=size,
                    created_at=clock.now(),
                )
            )
        remove_stored(previous)
    lot.updated_at = clock.now()
    db.commit()
    return get_lot(db, lot.id)


def delete_lot(db: Session, user: User, lot_id: int) -> None:
    lot = get_lot(db, lot_id)
    if lot.owner_id != user.id:
        raise BusinessError(403, "forbidden", texts.FORBIDDEN)
    if lot.bids_count:
        raise BusinessError(409, "lot_has_bids", texts.LOT_HAS_BIDS_DELETE)
    stored = lot.image.stored_name if lot.image else None
    db.query(WatchItem).filter(WatchItem.lot_id == lot.id).delete()
    db.query(Bid).filter(Bid.lot_id == lot.id).delete()
    if lot.image:
        db.delete(lot.image)
    db.delete(lot)
    db.commit()
    remove_stored(stored)


def place_bid(db: Session, user: User, lot_id: int, raw_amount: object) -> Bid:
    finalize_expired(db)
    lot = db.get(Lot, lot_id)
    if lot is None:
        raise BusinessError(404, "not_found", texts.LOT_NOT_FOUND)
    amount, error = parse_int(raw_amount)
    if error:
        raise validation_error({"amount": error})
    range_error = validate_bid_amount(amount)
    if range_error:
        raise validation_error({"amount": range_error})
    assert amount is not None
    if lot.owner_id == user.id:
        raise BusinessError(400, "bid_own_lot", texts.BID_OWN)
    moment = clock.now()
    if lot.status != "active" or as_utc(lot.ends_at) <= moment:
        raise BusinessError(400, "lot_finished", texts.LOT_FINISHED)
    minimum = lot.current_price + lot.bid_step
    if amount < minimum:
        raise BusinessError(
            400,
            "bid_too_low",
            f"Минимальная ставка: {format_money(minimum)}",
            meta={"min_bid": minimum},
        )
    result = db.execute(
        update(Lot)
        .where(
            Lot.id == lot.id,
            Lot.status == "active",
            Lot.current_price == lot.current_price,
            Lot.bids_count == lot.bids_count,
            Lot.ends_at > moment,
        )
        .values(current_price=amount, bids_count=lot.bids_count + 1, updated_at=moment)
    )
    if result.rowcount != 1:
        db.rollback()
        fresh = db.get(Lot, lot_id)
        if fresh is None:
            raise BusinessError(404, "not_found", texts.LOT_NOT_FOUND)
        if fresh.status != "active" or as_utc(fresh.ends_at) <= clock.now():
            raise BusinessError(400, "lot_finished", texts.LOT_FINISHED)
        raise BusinessError(409, "bid_conflict", texts.BID_CONFLICT)
    bid = Bid(lot_id=lot.id, user_id=user.id, amount=amount, created_at=moment)
    db.add(bid)
    db.commit()
    db.refresh(bid)
    return bid


def _watch(db: Session, user: User, lot_id: int) -> Lot:
    lot = db.get(Lot, lot_id)
    if lot is None:
        raise BusinessError(404, "not_found", texts.LOT_NOT_FOUND)
    if lot.owner_id == user.id:
        raise BusinessError(400, "watch_own_lot", texts.WATCH_OWN)
    return lot


def add_watch(db: Session, user: User, lot_id: int) -> bool:
    lot = _watch(db, user, lot_id)
    exists = (
        db.query(WatchItem)
        .filter(WatchItem.user_id == user.id, WatchItem.lot_id == lot.id)
        .one_or_none()
    )
    if exists is None:
        db.add(WatchItem(user_id=user.id, lot_id=lot.id, created_at=clock.now()))
        db.commit()
    return True


def remove_watch(db: Session, user: User, lot_id: int) -> bool:
    lot = db.get(Lot, lot_id)
    if lot is None:
        raise BusinessError(404, "not_found", texts.LOT_NOT_FOUND)
    db.query(WatchItem).filter(WatchItem.user_id == user.id, WatchItem.lot_id == lot.id).delete()
    db.commit()
    return False


def toggle_watch(db: Session, user: User, lot_id: int) -> bool:
    lot = db.get(Lot, lot_id)
    if lot is None:
        raise BusinessError(404, "not_found", texts.LOT_NOT_FOUND)
    exists = (
        db.query(WatchItem)
        .filter(WatchItem.user_id == user.id, WatchItem.lot_id == lot.id)
        .one_or_none()
    )
    if exists:
        return remove_watch(db, user, lot_id)
    return add_watch(db, user, lot_id)


def seller_lots(db: Session, owner_id: int) -> list[Lot]:
    finalize_expired(db)
    return (
        db.query(Lot)
        .options(joinedload(Lot.owner), joinedload(Lot.category), joinedload(Lot.image))
        .filter(Lot.owner_id == owner_id, Lot.status == "active")
        .order_by(Lot.created_at.desc(), Lot.id.desc())
        .all()
    )


def my_lots(db: Session, user: User) -> list[Lot]:
    finalize_expired(db)
    return (
        db.query(Lot)
        .options(joinedload(Lot.category), joinedload(Lot.image))
        .filter(Lot.owner_id == user.id)
        .order_by(Lot.created_at.desc())
        .all()
    )


def my_bids(db: Session, user: User) -> list[Bid]:
    finalize_expired(db)
    return (
        db.query(Bid)
        .options(joinedload(Bid.lot).joinedload(Lot.category))
        .filter(Bid.user_id == user.id)
        .order_by(Bid.created_at.desc())
        .all()
    )


def my_watchlist(db: Session, user: User) -> list[Lot]:
    finalize_expired(db)
    rows = (
        db.query(Lot)
        .join(WatchItem, WatchItem.lot_id == Lot.id)
        .options(joinedload(Lot.owner), joinedload(Lot.category), joinedload(Lot.image))
        .filter(WatchItem.user_id == user.id)
        .order_by(WatchItem.created_at.desc())
        .all()
    )
    return rows
