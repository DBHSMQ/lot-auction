from fastapi import APIRouter, Depends, Query, Request

from app.errors import BusinessError, validation_error
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import load_user, require_admin, require_user
from app.models import User
from app.present import listing_category_public, listing_public, lot_public, seller_public
from app.services.auction import seller_lots, watching_ids
from app.services.images import read_upload
from app.services.listings import (
    active_listing_categories,
    add_favorite,
    create_listing,
    delete_listing,
    favorited_ids,
    get_listing,
    my_favorites,
    my_listings,
    parse_listing_query,
    remove_favorite,
    search_listings,
    seller_listings,
    set_status,
    toggle_favorite,
    update_listing,
)
from app.web import enforce_csrf, read_body_files

router = APIRouter()


def _payload(db: Session, listing, viewer: User | None) -> dict:
    return listing_public(listing, viewer, favorited_ids(db, viewer))


def _query_source(
    q: str | None,
    category: str | None,
    city: str | None,
    price_from: str | None,
    price_to: str | None,
    condition: str | None,
    status: str | None,
    sort: str | None,
    page: str | None,
) -> dict:
    return {
        "q": q,
        "category": category,
        "city": city,
        "price_from": price_from,
        "price_to": price_to,
        "condition": condition,
        "status": status,
        "sort": sort,
        "page": page,
    }


async def _images(files: list) -> list[tuple[bytes, str]]:
    images: list[tuple[bytes, str]] = []
    for upload in files:
        try:
            parsed = await read_upload(upload)
        except BusinessError as exc:
            if "image" in exc.fields:
                raise validation_error({"photos": exc.fields["image"]}) from exc
            raise
        if parsed is not None:
            images.append(parsed)
    return images


@router.get("/listing-categories", tags=["listings"], summary="Разделы объявлений")
def api_listing_categories(db: Session = Depends(get_db)):
    return {"items": [listing_category_public(row) for row in active_listing_categories(db)]}


@router.get("/listings", tags=["listings"], summary="Поиск объявлений")
def api_listings(
    request: Request,
    db: Session = Depends(get_db),
    q: str | None = Query(None, description="Текст в названии, описании или городе"),
    category: str | None = Query(None, description="Id раздела или подраздела"),
    city: str | None = Query(None, description="Город, без учёта регистра"),
    price_from: str | None = Query(None, description="Цена от, целые рубли"),
    price_to: str | None = Query(None, description="Цена до, целые рубли"),
    condition: str | None = Query(None, description="new, used или пусто"),
    status: str | None = Query(None, description="active, sold или all. Архив в общую выдачу не входит"),
    sort: str | None = Query(None, description="newest, cheapest или expensive"),
    page: str | None = Query(None, description="Номер страницы, с 1"),
):
    viewer = load_user(request, db)
    query = parse_listing_query(
        _query_source(q, category, city, price_from, price_to, condition, status, sort, page)
    )
    items, total, pages = search_listings(db, query)
    fav = favorited_ids(db, viewer)
    return {
        "items": [listing_public(row, viewer, fav) for row in items],
        "page": query.page,
        "page_size": get_settings().page_size,
        "total": total,
        "pages": pages,
    }


@router.post("/listings", tags=["listings"], summary="Создать объявление")
async def api_create_listing(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    listing = create_listing(db, user, data, await _images(files))
    return _payload(db, listing, user)


@router.get("/listings/{listing_id}", tags=["listings"], summary="Карточка объявления")
def api_listing(listing_id: int, request: Request, db: Session = Depends(get_db)):
    viewer = load_user(request, db)
    listing = get_listing(db, listing_id, viewer)
    return _payload(db, listing, viewer)


@router.patch("/listings/{listing_id}", tags=["listings"], summary="Изменить своё объявление")
async def api_update_listing(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    listing = update_listing(db, user, listing_id, data, await _images(files))
    return _payload(db, listing, user)


@router.delete("/listings/{listing_id}", tags=["listings"], summary="Удалить своё объявление")
async def api_delete_listing(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    delete_listing(db, user, listing_id)
    return {"ok": True}


@router.post("/listings/{listing_id}/sold", tags=["listings"], summary="Отметить объявление проданным")
async def api_listing_sold(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    return _payload(db, set_status(db, user, listing_id, "sold"), user)


@router.post("/listings/{listing_id}/archive", tags=["listings"], summary="Снять объявление с публикации")
async def api_listing_archive(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    return _payload(db, set_status(db, user, listing_id, "archived"), user)


@router.post("/listings/{listing_id}/activate", tags=["listings"], summary="Снова опубликовать объявление")
async def api_listing_activate(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    return _payload(db, set_status(db, user, listing_id, "active"), user)


@router.get("/favorites", tags=["listings"], summary="Избранные объявления")
def api_favorites(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    fav = favorited_ids(db, user)
    return {"items": [listing_public(row, user, fav) for row in my_favorites(db, user)]}


@router.post("/favorites/{listing_id}", tags=["listings"], summary="Добавить объявление в избранное")
async def api_favorite_add(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    favorited = add_favorite(db, user, listing_id)
    return {"favorited": favorited, "listing": _payload(db, get_listing(db, listing_id, user), user)}


@router.delete("/favorites/{listing_id}", tags=["listings"], summary="Убрать объявление из избранного")
async def api_favorite_remove(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    favorited = remove_favorite(db, user, listing_id)
    return {"favorited": favorited}


@router.post("/favorites/{listing_id}/toggle", tags=["listings"], summary="Переключить избранное объявление")
async def api_favorite_toggle(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    favorited = toggle_favorite(db, user, listing_id)
    return {"favorited": favorited, "listing": _payload(db, get_listing(db, listing_id, user), user)}


@router.get("/users/me/listings", tags=["listings"], summary="Мои объявления")
def api_my_listings(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    fav = favorited_ids(db, user)
    return {"items": [listing_public(row, user, fav) for row in my_listings(db, user)]}


@router.get("/users/{user_id}", tags=["listings"], summary="Профиль продавца: контакты только для вошедших, активные объявления и лоты")
def api_seller(user_id: int, request: Request, db: Session = Depends(get_db)):
    from app.errors import BusinessError
    from app.texts import USER_NOT_FOUND

    viewer = load_user(request, db)
    seller = db.get(User, user_id)
    if seller is None:
        raise BusinessError(404, "not_found", USER_NOT_FOUND)
    fav = favorited_ids(db, viewer)
    watching = watching_ids(db, viewer)
    return {
        "user": seller_public(seller, viewer),
        "listings": [listing_public(row, viewer, fav) for row in seller_listings(db, seller.id)],
        "lots": [lot_public(row, viewer, watching) for row in seller_lots(db, seller.id)],
    }


@router.get("/admin/listings", tags=["admin"], summary="Объявления для модерации")
def api_admin_listings(
    request: Request,
    db: Session = Depends(get_db),
    q: str | None = Query(None),
    category: str | None = Query(None),
    city: str | None = Query(None),
    price_from: str | None = Query(None),
    price_to: str | None = Query(None),
    condition: str | None = Query(None),
    status: str | None = Query(None, description="active, sold, archived или all"),
    sort: str | None = Query(None),
    page: str | None = Query(None),
):
    viewer = require_admin(request, db)
    query = parse_listing_query(
        _query_source(q, category, city, price_from, price_to, condition, status, sort, page),
        manage=True,
    )
    items, total, pages = search_listings(db, query, manage=True)
    fav = favorited_ids(db, viewer)
    return {
        "items": [listing_public(row, viewer, fav) for row in items],
        "page": query.page,
        "page_size": get_settings().page_size,
        "total": total,
        "pages": pages,
    }


@router.post("/admin/listings/{listing_id}/status", tags=["admin"], summary="Сменить статус объявления")
async def api_admin_listing_status(listing_id: int, request: Request, db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    status = str(data.get("status") or "").strip().lower()
    return _payload(db, set_status(db, admin, listing_id, status, admin=True), admin)


@router.delete("/admin/listings/{listing_id}", tags=["admin"], summary="Удалить объявление")
async def api_admin_delete_listing(listing_id: int, request: Request, db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    delete_listing(db, admin, listing_id, admin=True)
    return {"ok": True}
