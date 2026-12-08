from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session, joinedload

from app import clock, texts
from app.config import get_settings
from app.database import get_db
from app.deps import load_user, require_admin, require_user
from app.errors import BusinessError, validation_error
from app.models import Bid, Category, Listing, Lot, User, WatchItem
from app.routers.files_api import router as files_router
from app.routers.listings_api import router as listings_router
from app.routers.messages_api import router as messages_router
from app.present import bid_public, category_public, lot_public, user_public
from app.services.accounts import (
    authenticate,
    create_category,
    create_session,
    delete_category,
    list_users,
    register_user,
    revoke_session,
    set_blocked,
    update_category,
    MISSING,
    update_profile,
    apply_profile_delay,
)
from app.services.avatars import delete_avatar, read_avatar_upload, save_avatar
from app.services.auction import (
    active_categories,
    add_watch,
    delete_lot,
    finalize_expired,
    get_lot,
    list_bids,
    my_bids,
    my_lots,
    my_watchlist,
    parse_catalog_query,
    place_bid,
    remove_watch,
    search_lots,
    toggle_watch,
    update_lot,
    watching_ids,
    winning_bid,
    create_lot,
)
from app.services.images import read_upload
from app.services.seed import reset_database
from app.web import SESSION_COOKIE, enforce_csrf, parse_bool, read_body

router = APIRouter(prefix="/api")
router.include_router(listings_router)
router.include_router(messages_router)
router.include_router(files_router)


def _lot_payload(db: Session, lot: Lot, viewer: User | None, *, with_bids: bool = False) -> dict:
    watching = watching_ids(db, viewer)
    leader = winning_bid(db, lot)
    payload = lot_public(lot, viewer, watching, leader)
    if with_bids:
        rows = list_bids(db, lot.id)
        payload["bids"] = [bid_public(row, viewer) for row in rows]
        payload["bids_truncated"] = lot.bids_count > len(rows)
    return payload


def _ensure_testing() -> None:
    if not get_settings().enable_test_endpoints:
        raise BusinessError(404, "not_found", texts.TEST_DISABLED)


@router.get("/health", tags=["service"], summary="Проверка живости и базы")
def health(db: Session = Depends(get_db)):
    from fastapi.responses import JSONResponse

    try:
        db.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse({"status": "error", "database": "error"}, status_code=503)
    return {"status": "ok", "database": "ok"}


@router.post("/auth/register", tags=["auth"], summary="Регистрация")
async def api_register(request: Request, db: Session = Depends(get_db)):
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    user = register_user(db, data.get("email"), data.get("password"), data.get("display_name"))
    token = create_session(db, user)
    response_body = {"user": user_public(user)}
    from fastapi.responses import JSONResponse

    response = JSONResponse(response_body, status_code=201)
    from app.web import remember_session

    remember_session(response, token)
    return response


@router.post("/auth/login", tags=["auth"], summary="Вход")
async def api_login(request: Request, db: Session = Depends(get_db)):
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    user = authenticate(db, data.get("email"), data.get("password"))
    token = create_session(db, user)
    from fastapi.responses import JSONResponse
    from app.web import remember_session

    response = JSONResponse({"user": user_public(user)})
    remember_session(response, token)
    return response


@router.post("/auth/logout", tags=["auth"], summary="Выход")
async def api_logout(request: Request, db: Session = Depends(get_db)):
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    revoke_session(db, request.cookies.get(SESSION_COOKIE))
    from fastapi.responses import JSONResponse
    from app.web import forget_session

    response = JSONResponse({"ok": True})
    forget_session(response)
    request.state.drop_session = True
    return response


@router.get("/auth/me", tags=["auth"], summary="Текущий пользователь")
def api_me(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    return {"user": user_public(user)}


@router.get("/categories", tags=["categories"], summary="Активные категории")
def api_categories(db: Session = Depends(get_db)):
    return {"items": [category_public(row) for row in active_categories(db)]}


@router.get("/lots", tags=["lots"], summary="Каталог")
def api_lots(request: Request, db: Session = Depends(get_db)):
    query = parse_catalog_query(dict(request.query_params))
    items, total, pages = search_lots(db, query)
    viewer = load_user(request, db)
    watching = watching_ids(db, viewer)
    return {
        "items": [lot_public(lot, viewer, watching) for lot in items],
        "page": query.page,
        "page_size": get_settings().page_size,
        "total": total,
        "pages": pages,
    }


@router.post("/lots", tags=["lots"], summary="Создать лот")
async def api_create_lot(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    image = await read_upload(upload)
    lot = create_lot(db, user, data, image)
    return _lot_payload(db, lot, user)


@router.get("/lots/{lot_id}", tags=["lots"], summary="Карточка лота")
def api_lot(lot_id: int, request: Request, db: Session = Depends(get_db)):
    viewer = load_user(request, db)
    lot = get_lot(db, lot_id)
    return _lot_payload(db, lot, viewer, with_bids=True)


@router.patch("/lots/{lot_id}", tags=["lots"], summary="Изменить лот")
async def api_update_lot(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    image = await read_upload(upload)
    lot = update_lot(db, user, lot_id, data, image)
    return _lot_payload(db, lot, user)


@router.delete("/lots/{lot_id}", tags=["lots"], summary="Удалить лот")
async def api_delete_lot(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    delete_lot(db, user, lot_id)
    return {"ok": True}


@router.get("/lots/{lot_id}/bids", tags=["bids"], summary="Ставки лота")
def api_bids(lot_id: int, request: Request, db: Session = Depends(get_db)):
    viewer = load_user(request, db)
    lot = get_lot(db, lot_id)
    rows = list_bids(db, lot.id)
    return {
        "items": [bid_public(row, viewer) for row in rows],
        "bids_count": lot.bids_count,
        "truncated": lot.bids_count > len(rows),
    }


@router.post("/lots/{lot_id}/bids", tags=["bids"], summary="Сделать ставку")
async def api_place_bid(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    bid = place_bid(db, user, lot_id, data.get("amount"))
    bid = db.query(Bid).options(joinedload(Bid.user)).filter(Bid.id == bid.id).one()
    lot = get_lot(db, lot_id)
    return {"bid": bid_public(bid, user), "lot": _lot_payload(db, lot, user, with_bids=True)}


@router.get("/lots/{lot_id}/live", tags=["bids"], summary="Снимок для опроса карточки")
def api_live(lot_id: int, request: Request, db: Session = Depends(get_db)):
    viewer = load_user(request, db)
    lot = get_lot(db, lot_id)
    return _lot_payload(db, lot, viewer, with_bids=True)


@router.get("/watchlist", tags=["watchlist"], summary="Избранное")
def api_watchlist(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    watching = watching_ids(db, user)
    return {"items": [lot_public(lot, user, watching) for lot in my_watchlist(db, user)]}


@router.post("/watchlist/{lot_id}", tags=["watchlist"], summary="Добавить в избранное")
async def api_watch_add(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    watching = add_watch(db, user, lot_id)
    return {"watching": watching, "lot_id": lot_id}


@router.delete("/watchlist/{lot_id}", tags=["watchlist"], summary="Убрать из избранного")
async def api_watch_remove(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    watching = remove_watch(db, user, lot_id)
    return {"watching": watching, "lot_id": lot_id}


@router.post("/watchlist/{lot_id}/toggle", tags=["watchlist"], summary="Переключить избранное")
async def api_watch_toggle(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    watching = toggle_watch(db, user, lot_id)
    return {"watching": watching, "lot_id": lot_id}


@router.get("/users/me/lots", tags=["profile"], summary="Мои лоты")
def api_my_lots(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    watching = watching_ids(db, user)
    return {"items": [lot_public(lot, user, watching) for lot in my_lots(db, user)]}


@router.get("/users/me/bids", tags=["profile"], summary="Мои ставки")
def api_my_bids(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    rows = my_bids(db, user)
    items = []
    for row in rows:
        payload = bid_public(row, user)
        payload["lot_title"] = row.lot.title
        payload["lot_status"] = row.lot.status
        payload["winning"] = row.lot.bids_count > 0 and row.amount == row.lot.current_price
        items.append(payload)
    return {"items": items}


def _sent(data: dict, key: str) -> object:
    return data[key] if key in data else MISSING


async def _save_profile(request: Request, db: Session) -> dict:
    user = require_user(request, db)
    data, _upload = await read_body(request)
    data.pop("avatar", None)
    enforce_csrf(request, data.get("csrf_token"))
    await apply_profile_delay()
    updated = update_profile(
        db,
        user,
        data.get("display_name", user.display_name),
        data.get("current_password"),
        data.get("new_password"),
        phone=_sent(data, "phone"),
        email=_sent(data, "email"),
        contact_email=_sent(data, "contact_email"),
    )
    return {"user": user_public(updated)}


@router.get("/me", tags=["profile"], summary="Текущий профиль")
def api_profile_get(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    return {"user": user_public(user)}


@router.patch("/me", tags=["profile"], summary="Изменить свой профиль")
async def api_profile_patch(request: Request, db: Session = Depends(get_db)):
    return await _save_profile(request, db)


@router.patch("/users/me", tags=["profile"], summary="Изменить свой профиль, с искусственной задержкой")
async def api_profile(request: Request, db: Session = Depends(get_db)):
    return await _save_profile(request, db)


@router.post("/me/avatar", tags=["profile"], summary="Загрузить аватар")
async def api_avatar_upload(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    raw = await read_avatar_upload(data.get("avatar"))
    if raw is None:
        raise validation_error({"avatar": texts.AVATAR_TYPE})
    return {"user": user_public(save_avatar(db, user, raw))}


@router.delete("/me/avatar", tags=["profile"], summary="Удалить аватар")
async def api_avatar_delete(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    return {"user": user_public(delete_avatar(db, user))}


@router.get("/admin/stats", tags=["admin"], summary="Сводка")
def api_stats(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    finalize_expired(db)
    return {
        "users": db.query(User).count(),
        "lots": db.query(Lot).count(),
        "bids": db.query(Bid).count(),
        "active_lots": db.query(Lot).filter(Lot.status == "active").count(),
        "listings": db.query(Listing).count(),
        "active_listings": db.query(Listing).filter(Listing.status == "active").count(),
    }


@router.get("/admin/users", tags=["admin"], summary="Пользователи")
def api_admin_users(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    return {"items": [user_public(row) for row in list_users(db, request.query_params.get("q"))]}


@router.post("/admin/users/{user_id}/block", tags=["admin"], summary="Заблокировать")
async def api_block(user_id: int, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    return {"user": user_public(set_blocked(db, actor, user_id, True))}


@router.post("/admin/users/{user_id}/unblock", tags=["admin"], summary="Разблокировать")
async def api_unblock(user_id: int, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    return {"user": user_public(set_blocked(db, actor, user_id, False))}


@router.post("/admin/categories", tags=["admin"], summary="Создать категорию")
async def api_category_create(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    return category_public(create_category(db, data.get("name")))


@router.patch("/admin/categories/{category_id}", tags=["admin"], summary="Изменить категорию")
async def api_category_update(category_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    active = parse_bool(data.get("is_active")) if "is_active" in data else None
    name = data.get("name") if "name" in data else None
    return category_public(update_category(db, category_id, name, active))


@router.delete("/admin/categories/{category_id}", tags=["admin"], summary="Удалить пустую категорию")
async def api_category_delete(category_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    delete_category(db, category_id)
    return {"ok": True}


@router.post("/testing/reset", tags=["testing"], summary="Очистить базу и заново засеять")
def api_reset(request: Request, db: Session = Depends(get_db)):
    _ensure_testing()
    import secrets

    expected = (get_settings().test_reset_token or "").strip()
    if expected:
        supplied = request.headers.get("x-test-token") or ""
        if len(supplied) != len(expected) or not secrets.compare_digest(supplied, expected):
            raise BusinessError(403, "forbidden", texts.TEST_TOKEN)
    reset_database(db)
    return {"ok": True, "seeded": True}


@router.post("/testing/lots/{lot_id}/expire", tags=["testing"], summary="Закрыть лот по времени")
def api_expire(lot_id: int, db: Session = Depends(get_db)):
    _ensure_testing()
    lot = db.get(Lot, lot_id)
    if lot is None:
        raise BusinessError(404, "not_found", texts.LOT_NOT_FOUND)
    lot.ends_at = clock.now() - timedelta(seconds=60)
    lot.updated_at = clock.now()
    db.commit()
    finalize_expired(db)
    fresh = get_lot(db, lot_id)
    return _lot_payload(db, fresh, None)


@router.get("/testing/snapshot", tags=["testing"], summary="Снимок таблиц без паролей")
def api_snapshot(db: Session = Depends(get_db)):
    _ensure_testing()
    finalize_expired(db)
    users = [
        {
            "id": row.id,
            "email": row.email,
            "display_name": row.display_name,
            "role": row.role,
            "is_blocked": row.is_blocked,
        }
        for row in db.query(User).order_by(User.id).all()
    ]
    categories = [
        category_public(row) for row in db.query(Category).order_by(Category.id).all()
    ]
    lots = [
        {
            "id": row.id,
            "title": row.title,
            "owner_id": row.owner_id,
            "category_id": row.category_id,
            "start_price": row.start_price,
            "bid_step": row.bid_step,
            "current_price": row.current_price,
            "bids_count": row.bids_count,
            "status": row.status,
            "duration_hours": row.duration_hours,
        }
        for row in db.query(Lot).order_by(Lot.id).all()
    ]
    bids = [
        {"id": row.id, "lot_id": row.lot_id, "user_id": row.user_id, "amount": row.amount}
        for row in db.query(Bid).order_by(Bid.id).all()
    ]
    watch = [
        {"user_id": row.user_id, "lot_id": row.lot_id}
        for row in db.query(WatchItem).order_by(WatchItem.user_id, WatchItem.lot_id).all()
    ]
    from app.models import ListingCategory, ListingFavorite
    from app.present import listing_category_public

    listing_categories = [
        listing_category_public(row)
        for row in db.query(ListingCategory).order_by(ListingCategory.id).all()
    ]
    listings = [
        {
            "id": row.id,
            "title": row.title,
            "owner_id": row.owner_id,
            "category_id": row.category_id,
            "price": row.price,
            "city": row.city,
            "condition": row.condition,
            "status": row.status,
        }
        for row in db.query(Listing).order_by(Listing.id).all()
    ]
    favorites = [
        {"user_id": row.user_id, "listing_id": row.listing_id}
        for row in db.query(ListingFavorite).order_by(ListingFavorite.user_id, ListingFavorite.listing_id).all()
    ]
    return {
        "users": users,
        "categories": categories,
        "lots": lots,
        "bids": bids,
        "watchlist": watch,
        "listing_categories": listing_categories,
        "listings": listings,
        "favorites": favorites,
    }
