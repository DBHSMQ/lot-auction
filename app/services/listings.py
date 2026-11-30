from dataclasses import dataclass

from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app import clock, texts
from app.config import get_settings
from app.constants import LISTING_PHOTOS_MAX, PRICE_MAX
from app.errors import BusinessError, validation_error
from app.models import Listing, ListingCategory, ListingFavorite, ListingImage, User
from app.security import like_pattern, normalize_text
from app.services.images import remove_stored, write_image_bytes
from app.validators import (
    parse_int,
    validate_city,
    validate_condition,
    validate_description,
    validate_listing_price,
    validate_search,
    validate_title,
)

SORTS = {
    "newest": (Listing.created_at.desc(), Listing.id.desc()),
    "cheapest": (Listing.price.asc(), Listing.id.asc()),
    "expensive": (Listing.price.desc(), Listing.id.desc()),
}
SORT_ALIASES = {"price_asc": "cheapest", "price_desc": "expensive"}
PUBLIC_STATUSES = {"active", "sold", "all"}
MANAGE_STATUSES = {"active", "sold", "archived", "all"}


@dataclass
class ListingQuery:
    q: str
    category_id: int | None
    city: str
    city_label: str
    price_from: int | None
    price_to: int | None
    condition: str
    status: str
    sort: str
    page: int


def _bound(raw: object, field: str) -> int | None:
    if raw in (None, ""):
        return None
    value, error = parse_int(raw)
    if error or value is None:
        raise validation_error({field: error or texts.INTEGER_REQUIRED})
    if value > PRICE_MAX:
        raise validation_error({field: texts.LISTING_PRICE_RULES})
    return value


def parse_listing_query(source: dict, *, manage: bool = False) -> ListingQuery:
    text, error = validate_search(source.get("q"))
    if error:
        raise validation_error({"q": error})
    allowed = MANAGE_STATUSES if manage else PUBLIC_STATUSES
    default_status = "all" if manage else "active"
    status = str(source.get("status") or default_status).strip().lower()
    if status not in allowed:
        status = default_status
    sort = str(source.get("sort") or "newest").strip().lower()
    sort = SORT_ALIASES.get(sort, sort)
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
    city = ""
    city_label = ""
    raw_city = source.get("city")
    if raw_city not in (None, ""):
        parsed_city, city_error = validate_city(raw_city)
        if city_error or parsed_city is None:
            raise validation_error({"city": city_error or texts.CITY_RULES})
        city_label = parsed_city
        city = normalize_text(parsed_city)
    price_from = _bound(source.get("price_from"), "price_from")
    price_to = _bound(source.get("price_to"), "price_to")
    if price_from is not None and price_to is not None and price_from > price_to:
        raise validation_error({"price_from": texts.PRICE_ORDER})
    condition = ""
    raw_condition = source.get("condition")
    if raw_condition not in (None, "", "all"):
        parsed_condition, condition_error = validate_condition(raw_condition)
        if condition_error or parsed_condition is None:
            raise validation_error({"condition": condition_error or texts.CONDITION_RULES})
        condition = parsed_condition
    return ListingQuery(
        q=text,
        category_id=category_id,
        city=city,
        city_label=city_label,
        price_from=price_from,
        price_to=price_to,
        condition=condition,
        status=status,
        sort=sort,
        page=page,
    )


def _category_ids(db: Session, category_id: int | None) -> list[int] | None:
    if category_id is None:
        return None
    row = db.get(ListingCategory, category_id)
    if row is None:
        return []
    children = [
        child_id
        for (child_id,) in db.query(ListingCategory.id).filter(ListingCategory.parent_id == row.id).all()
    ]
    return children or [row.id]


def _filtered(db: Session, query: ListingQuery, *, manage: bool):
    stmt = db.query(Listing)
    if query.status == "all":
        if not manage:
            stmt = stmt.filter(Listing.status.in_(("active", "sold")))
    else:
        stmt = stmt.filter(Listing.status == query.status)
    ids = _category_ids(db, query.category_id)
    if ids is not None:
        if not ids:
            stmt = stmt.filter(Listing.id < 0)
        else:
            stmt = stmt.filter(Listing.category_id.in_(ids))
    if query.city:
        stmt = stmt.filter(Listing.city_norm == query.city)
    if query.price_from is not None:
        stmt = stmt.filter(Listing.price >= query.price_from)
    if query.price_to is not None:
        stmt = stmt.filter(Listing.price <= query.price_to)
    if query.condition:
        stmt = stmt.filter(Listing.condition == query.condition)
    if query.q:
        pattern = like_pattern(normalize_text(query.q))
        stmt = stmt.filter(
            or_(
                Listing.title_norm.like(pattern, escape="\\"),
                Listing.description_norm.like(pattern, escape="\\"),
                Listing.city_norm.like(pattern, escape="\\"),
            )
        )
    return stmt


def _load_options():
    return (
        joinedload(Listing.owner),
        joinedload(Listing.category).joinedload(ListingCategory.parent),
        joinedload(Listing.images),
    )


def search_listings(db: Session, query: ListingQuery, *, manage: bool = False) -> tuple[list[Listing], int, int]:
    page_size = get_settings().page_size
    stmt = _filtered(db, query, manage=manage)
    total = stmt.count()
    pages = 0 if total == 0 else (total + page_size - 1) // page_size
    items = (
        stmt.options(*_load_options())
        .order_by(*SORTS[query.sort])
        .offset((query.page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return items, total, pages


def get_listing(db: Session, listing_id: int, viewer: User | None = None, *, manage: bool = False) -> Listing:
    listing = (
        db.query(Listing)
        .options(*_load_options())
        .filter(Listing.id == listing_id)
        .one_or_none()
    )
    if listing is None:
        raise BusinessError(404, "not_found", texts.LISTING_NOT_FOUND)
    if listing.status == "archived" and not manage:
        if viewer is None or (viewer.id != listing.owner_id and viewer.role != "admin"):
            raise BusinessError(404, "not_found", texts.LISTING_NOT_FOUND)
    return listing


def active_listing_categories(db: Session) -> list[ListingCategory]:
    return (
        db.query(ListingCategory)
        .filter(ListingCategory.is_active.is_(True))
        .order_by(ListingCategory.sort_order.asc(), ListingCategory.id.asc())
        .all()
    )


def category_tree(rows: list[ListingCategory]) -> list[dict]:
    children: dict[int | None, list[ListingCategory]] = {}
    for row in rows:
        children.setdefault(row.parent_id, []).append(row)
    tree = []
    for root in children.get(None, []):
        tree.append({"category": root, "children": children.get(root.id, [])})
    return tree


def listing_cities(db: Session) -> list[str]:
    rows = db.query(Listing.city).distinct().order_by(Listing.city.asc()).all()
    return [row[0] for row in rows]


def favorited_ids(db: Session, user: User | None) -> set[int]:
    if user is None:
        return set()
    rows = db.query(ListingFavorite.listing_id).filter(ListingFavorite.user_id == user.id).all()
    return {row[0] for row in rows}


def _leaf_category(db: Session, raw: object) -> tuple[ListingCategory | None, str | None]:
    category_id, error = parse_int(raw)
    if error or category_id is None:
        return None, texts.CATEGORY_REQUIRED
    category = db.get(ListingCategory, category_id)
    if category is None:
        return None, texts.CATEGORY_REQUIRED
    if not category.is_active:
        return None, texts.CATEGORY_INACTIVE
    has_child = db.query(ListingCategory.id).filter(ListingCategory.parent_id == category.id).first()
    if has_child is not None:
        return None, texts.LISTING_LEAF
    return category, None


def _owned(listing: Listing, user: User) -> None:
    if listing.owner_id != user.id and user.role != "admin":
        raise BusinessError(403, "forbidden", texts.FORBIDDEN)


def _id_list(raw: object) -> list[int]:
    if raw in (None, ""):
        return []
    parts: list[object]
    if isinstance(raw, list):
        parts = []
        for item in raw:
            if isinstance(item, str) and "," in item:
                parts.extend(piece for piece in item.split(","))
            else:
                parts.append(item)
    else:
        parts = [piece for piece in str(raw).replace(";", ",").split(",")]
    ids: list[int] = []
    for part in parts:
        if str(part).strip() == "":
            continue
        value, error = parse_int(part)
        if error or value is None:
            raise validation_error({"remove_image_ids": error or texts.INTEGER_REQUIRED})
        ids.append(value)
    return ids


def _attach(db: Session, listing: Listing, images: list[tuple[bytes, str]], *, replace_ids: list[int] | None = None) -> None:
    existing = list(listing.images)
    remove_ids = set(replace_ids or [])
    kept = [image for image in existing if image.id not in remove_ids]
    if len(kept) + len(images) > LISTING_PHOTOS_MAX:
        raise validation_error({"photos": texts.PHOTOS_MAX})
    for image in existing:
        if image.id in remove_ids:
            remove_stored(image.stored_name)
            db.delete(image)
    position = max((image.position for image in kept), default=0)
    moment = clock.now()
    for data, kind in images:
        position += 1
        stored, size = write_image_bytes(data, kind)
        image = ListingImage(
            listing_id=listing.id,
            stored_name=stored,
            content_type=kind,
            size_bytes=size,
            position=position,
            created_at=moment,
        )
        db.add(image)
        listing.images.append(image)


def create_listing(db: Session, user: User, data: dict, images: list[tuple[bytes, str]]) -> Listing:
    fields: dict[str, str] = {}
    title, title_error = validate_title(data.get("title"))
    description, description_error = validate_description(data.get("description"))
    if title_error:
        fields["title"] = title_error
    if description_error:
        fields["description"] = description_error
    category, category_error = _leaf_category(db, data.get("category_id"))
    if category_error:
        fields["category_id"] = category_error
    price, price_error = validate_listing_price(data.get("price"))
    if price_error:
        fields["price"] = price_error
    city, city_error = validate_city(data.get("city"))
    if city_error:
        fields["city"] = city_error
    condition, condition_error = validate_condition(data.get("condition"))
    if condition_error:
        fields["condition"] = condition_error
    if len(images) > LISTING_PHOTOS_MAX:
        fields["photos"] = texts.PHOTOS_MAX
    if fields:
        raise validation_error(fields)
    assert title and description and category and price is not None and city and condition
    moment = clock.now()
    listing = Listing(
        owner_id=user.id,
        category_id=category.id,
        title=title,
        title_norm=normalize_text(title),
        description=description,
        description_norm=normalize_text(description),
        price=price,
        city=city,
        city_norm=normalize_text(city),
        condition=condition,
        status="active",
        created_at=moment,
        updated_at=moment,
    )
    db.add(listing)
    db.flush()
    _attach(db, listing, images)
    db.commit()
    return get_listing(db, listing.id, user, manage=True)


def update_listing(
    db: Session,
    user: User,
    listing_id: int,
    data: dict,
    images: list[tuple[bytes, str]],
) -> Listing:
    listing = get_listing(db, listing_id, user, manage=True)
    _owned(listing, user)
    remove_ids = _id_list(data.get("remove_image_ids")) if "remove_image_ids" in data else []
    fields: dict[str, str] = {}
    if "title" in data:
        title, error = validate_title(data.get("title"))
        if error or title is None:
            fields["title"] = error or texts.TITLE_RULES
        else:
            listing.title = title
            listing.title_norm = normalize_text(title)
    if "description" in data:
        description, error = validate_description(data.get("description"))
        if error or description is None:
            fields["description"] = error or texts.DESCRIPTION_RULES
        else:
            listing.description = description
            listing.description_norm = normalize_text(description)
    if "category_id" in data:
        category, error = _leaf_category(db, data.get("category_id"))
        if error or category is None:
            fields["category_id"] = error or texts.CATEGORY_REQUIRED
        else:
            listing.category_id = category.id
    if "price" in data:
        price, error = validate_listing_price(data.get("price"))
        if error or price is None:
            fields["price"] = error or texts.LISTING_PRICE_RULES
        else:
            listing.price = price
    if "city" in data:
        city, error = validate_city(data.get("city"))
        if error or city is None:
            fields["city"] = error or texts.CITY_RULES
        else:
            listing.city = city
            listing.city_norm = normalize_text(city)
    if "condition" in data:
        condition, error = validate_condition(data.get("condition"))
        if error or condition is None:
            fields["condition"] = error or texts.CONDITION_RULES
        else:
            listing.condition = condition
    if fields:
        db.rollback()
        raise validation_error(fields)
    listing.updated_at = clock.now()
    try:
        _attach(db, listing, images, replace_ids=remove_ids)
    except BusinessError:
        db.rollback()
        raise
    db.commit()
    return get_listing(db, listing.id, user, manage=True)


def set_status(db: Session, user: User, listing_id: int, status: str, *, admin: bool = False) -> Listing:
    if status not in {"active", "sold", "archived"}:
        raise validation_error({"status": texts.LISTING_STATUS})
    listing = get_listing(db, listing_id, user, manage=True)
    if admin and user.role != "admin":
        raise BusinessError(403, "forbidden", texts.FORBIDDEN)
    if not admin:
        _owned(listing, user)
    listing.status = status
    listing.updated_at = clock.now()
    db.commit()
    return get_listing(db, listing.id, user, manage=True)


def delete_listing(db: Session, user: User, listing_id: int, *, admin: bool = False) -> None:
    listing = get_listing(db, listing_id, user, manage=True)
    if admin and user.role != "admin":
        raise BusinessError(403, "forbidden", texts.FORBIDDEN)
    if not admin:
        _owned(listing, user)
    for image in list(listing.images):
        remove_stored(image.stored_name)
        db.delete(image)
    db.query(ListingFavorite).filter(ListingFavorite.listing_id == listing.id).delete()
    db.delete(listing)
    db.commit()


def add_favorite(db: Session, user: User, listing_id: int) -> bool:
    listing = get_listing(db, listing_id, user)
    if listing.owner_id == user.id:
        raise BusinessError(400, "favorite_own_listing", texts.FAVORITE_OWN)
    existing = db.get(ListingFavorite, {"user_id": user.id, "listing_id": listing.id})
    if existing is None:
        db.add(ListingFavorite(user_id=user.id, listing_id=listing.id, created_at=clock.now()))
        db.commit()
    return True


def remove_favorite(db: Session, user: User, listing_id: int) -> bool:
    db.query(ListingFavorite).filter(
        ListingFavorite.user_id == user.id,
        ListingFavorite.listing_id == listing_id,
    ).delete()
    db.commit()
    return False


def toggle_favorite(db: Session, user: User, listing_id: int) -> bool:
    listing = get_listing(db, listing_id, user)
    if listing.owner_id == user.id:
        raise BusinessError(400, "favorite_own_listing", texts.FAVORITE_OWN)
    existing = db.get(ListingFavorite, {"user_id": user.id, "listing_id": listing.id})
    if existing is None:
        db.add(ListingFavorite(user_id=user.id, listing_id=listing.id, created_at=clock.now()))
        db.commit()
        return True
    db.delete(existing)
    db.commit()
    return False


def my_listings(db: Session, user: User) -> list[Listing]:
    return (
        db.query(Listing)
        .options(*_load_options())
        .filter(Listing.owner_id == user.id)
        .order_by(Listing.created_at.desc(), Listing.id.desc())
        .all()
    )


def my_favorites(db: Session, user: User) -> list[Listing]:
    rows = (
        db.query(Listing)
        .join(ListingFavorite, ListingFavorite.listing_id == Listing.id)
        .options(*_load_options())
        .filter(ListingFavorite.user_id == user.id)
        .order_by(ListingFavorite.created_at.desc(), Listing.id.desc())
        .all()
    )
    return rows


def seller_listings(db: Session, owner_id: int) -> list[Listing]:
    return (
        db.query(Listing)
        .options(*_load_options())
        .filter(Listing.owner_id == owner_id, Listing.status == "active")
        .order_by(Listing.created_at.desc(), Listing.id.desc())
        .all()
    )
