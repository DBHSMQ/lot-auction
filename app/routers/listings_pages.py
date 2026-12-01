from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import load_user
from app.errors import BusinessError, validation_error
from app.models import User
from app.present import listing_public, lot_public, seller_public
from app.routers.pages import guest_redirect, render
from app.services.auction import seller_lots, watching_ids
from app.services.avatars import avatar_etag
from app.services.images import read_upload
from app.services.listings import (
    active_listing_categories,
    category_tree,
    create_listing,
    delete_listing,
    favorited_ids,
    get_listing,
    listing_cities,
    my_favorites,
    my_listings,
    parse_listing_query,
    search_listings,
    seller_listings,
    set_status,
    toggle_favorite,
    update_listing,
)
from app.texts import FORBIDDEN, USER_NOT_FOUND
from app.web import enforce_csrf, read_body_files, redirect, safe_next

router = APIRouter()


def _tree(db: Session):
    return category_tree(active_listing_categories(db))


def _cards(db: Session, rows, user):
    fav = favorited_ids(db, user)
    return [listing_public(row, user, fav) for row in rows]


def _values(data: dict | None, listing: dict | None) -> dict:
    def pick(key: str) -> str:
        if data is not None and key in data and data[key] is not None:
            return str(data[key])
        if listing is not None and listing.get(key) is not None:
            return str(listing[key])
        return ""

    return {
        "title": pick("title"),
        "description": pick("description"),
        "category_id": pick("category_id"),
        "price": pick("price"),
        "city": pick("city"),
        "condition": pick("condition"),
    }


def _href(query, page: int, path: str = "/listings") -> str:
    params = {"status": query.status, "sort": query.sort, "page": page}
    if query.q:
        params["q"] = query.q
    if query.category_id:
        params["category"] = query.category_id
    if query.city_label:
        params["city"] = query.city_label
    if query.price_from is not None:
        params["price_from"] = query.price_from
    if query.price_to is not None:
        params["price_to"] = query.price_to
    if query.condition:
        params["condition"] = query.condition
    return path + "?" + urlencode(params)


async def _images(files: list) -> list[tuple[bytes, str]]:
    images = []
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


def _member(request: Request, user):
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    return None


def _admin_only(request: Request, user):
    bounced = _member(request, user)
    if bounced:
        return bounced
    if user.role != "admin":
        return render(request, "error.html", 403, page_id="error", user=user, code=403, message=FORBIDDEN)
    return None


@router.get("/", include_in_schema=False)
def home_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    query = parse_listing_query({})
    items, _total, _pages = search_listings(db, query)
    return render(
        request,
        "home.html",
        page_id="home",
        user=user,
        tree=_tree(db),
        cities=listing_cities(db),
        listings=_cards(db, items, user),
    )


@router.get("/listings", include_in_schema=False)
def listings_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    tree = _tree(db)
    cities = listing_cities(db)
    try:
        query = parse_listing_query(dict(request.query_params))
    except BusinessError as exc:
        return render(
            request,
            "listings.html",
            exc.status_code,
            page_id="listings",
            user=user,
            listings=[],
            total=0,
            pages=0,
            tree=tree,
            cities=cities,
            errors=exc.fields,
            q=str(request.query_params.get("q") or ""),
            category_id=str(request.query_params.get("category") or ""),
            city_value=str(request.query_params.get("city") or ""),
            price_from=str(request.query_params.get("price_from") or ""),
            price_to=str(request.query_params.get("price_to") or ""),
            condition=str(request.query_params.get("condition") or ""),
            status=str(request.query_params.get("status") or "active"),
            sort=str(request.query_params.get("sort") or "newest"),
            page=1,
            prev_url="",
            next_url="",
        )
    items, total, pages = search_listings(db, query)
    return render(
        request,
        "listings.html",
        page_id="listings",
        user=user,
        listings=_cards(db, items, user),
        total=total,
        pages=pages,
        tree=tree,
        cities=cities,
        errors={},
        q=query.q,
        category_id=str(query.category_id or ""),
        city_value=query.city_label,
        price_from="" if query.price_from is None else str(query.price_from),
        price_to="" if query.price_to is None else str(query.price_to),
        condition=query.condition,
        status=query.status,
        sort=query.sort,
        page=query.page,
        prev_url=_href(query, query.page - 1) if query.page > 1 else "",
        next_url=_href(query, query.page + 1) if pages and query.page < pages else "",
    )


@router.get("/listings/new", include_in_schema=False)
def listing_new_form(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _member(request, user)
    if bounced:
        return bounced
    return render(
        request,
        "listing_form.html",
        page_id="listing-new",
        user=user,
        mode="create",
        listing=None,
        values=_values(None, None),
        tree=_tree(db),
        errors={},
        form_error="",
    )


@router.post("/listings/new", include_in_schema=False)
async def listing_new_submit(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _member(request, user)
    if bounced:
        return bounced
    data, files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        listing = create_listing(db, user, data, await _images(files))
    except BusinessError as exc:
        return render(
            request,
            "listing_form.html",
            exc.status_code,
            page_id="listing-new",
            user=user,
            mode="create",
            listing=None,
            values=_values(data, None),
            tree=_tree(db),
            errors=exc.fields,
            form_error="" if exc.fields else exc.detail,
        )
    return redirect(request, f"/listings/{listing.id}", flash="Объявление опубликовано")


@router.get("/listings/{listing_id}", include_in_schema=False)
def listing_page(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    listing = get_listing(db, listing_id, user)
    payload = listing_public(listing, user, favorited_ids(db, user))
    return render(request, "listing.html", page_id="listing", user=user, listing=payload)


@router.get("/listings/{listing_id}/edit", include_in_schema=False)
def listing_edit_form(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _member(request, user)
    if bounced:
        return bounced
    listing = get_listing(db, listing_id, user, manage=True)
    if listing.owner_id != user.id and user.role != "admin":
        return render(request, "error.html", 403, page_id="error", user=user, code=403, message=FORBIDDEN)
    payload = listing_public(listing, user, favorited_ids(db, user))
    return render(
        request,
        "listing_form.html",
        page_id="listing-edit",
        user=user,
        mode="edit",
        listing=payload,
        values=_values(None, payload),
        tree=_tree(db),
        errors={},
        form_error="",
    )


@router.post("/listings/{listing_id}/edit", include_in_schema=False)
async def listing_edit_submit(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _member(request, user)
    if bounced:
        return bounced
    data, files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        listing = update_listing(db, user, listing_id, data, await _images(files))
    except BusinessError as exc:
        current = None
        try:
            current = listing_public(get_listing(db, listing_id, user, manage=True), user, set())
        except BusinessError:
            return render(request, "error.html", exc.status_code, page_id="error", user=user, code=exc.status_code, message=exc.detail)
        return render(
            request,
            "listing_form.html",
            exc.status_code,
            page_id="listing-edit",
            user=user,
            mode="edit",
            listing=current,
            values=_values(data, current),
            tree=_tree(db),
            errors=exc.fields,
            form_error="" if exc.fields else exc.detail,
        )
    return redirect(request, f"/listings/{listing.id}", flash="Объявление сохранено")


async def _status_post(listing_id: int, status: str, request: Request, db: Session, *, admin: bool = False):
    user = load_user(request, db)
    bounced = _admin_only(request, user) if admin else _member(request, user)
    if bounced:
        return bounced
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    fallback = "/admin/listings" if admin else f"/listings/{listing_id}"
    try:
        set_status(db, user, listing_id, status, admin=admin)
    except BusinessError as exc:
        return render(request, "error.html", exc.status_code, page_id="error", user=user, code=exc.status_code, message=exc.detail)
    target = safe_next(str(data.get("next") or fallback))
    return redirect(request, target, flash="Статус объявления обновлён")


@router.post("/listings/{listing_id}/sold", include_in_schema=False)
async def listing_sold(listing_id: int, request: Request, db: Session = Depends(get_db)):
    return await _status_post(listing_id, "sold", request, db)


@router.post("/listings/{listing_id}/archive", include_in_schema=False)
async def listing_archive(listing_id: int, request: Request, db: Session = Depends(get_db)):
    return await _status_post(listing_id, "archived", request, db)


@router.post("/listings/{listing_id}/activate", include_in_schema=False)
async def listing_activate(listing_id: int, request: Request, db: Session = Depends(get_db)):
    return await _status_post(listing_id, "active", request, db)


@router.post("/listings/{listing_id}/delete", include_in_schema=False)
async def listing_delete(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _member(request, user)
    if bounced:
        return bounced
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        delete_listing(db, user, listing_id)
    except BusinessError as exc:
        return render(request, "error.html", exc.status_code, page_id="error", user=user, code=exc.status_code, message=exc.detail)
    target = safe_next(str(data.get("next") or "/my/listings"))
    return redirect(request, target, flash="Объявление удалено")


@router.get("/my/listings", include_in_schema=False)
def my_listings_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _member(request, user)
    if bounced:
        return bounced
    return render(
        request,
        "my_listings.html",
        page_id="my-listings",
        user=user,
        listings=_cards(db, my_listings(db, user), user),
    )


@router.get("/favorites", include_in_schema=False)
def favorites_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _member(request, user)
    if bounced:
        return bounced
    return render(
        request,
        "favorites.html",
        page_id="favorites",
        user=user,
        listings=_cards(db, my_favorites(db, user), user),
    )


@router.post("/favorites/{listing_id}/toggle", include_in_schema=False)
async def favorite_toggle(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    nxt = safe_next(str(data.get("next") or f"/listings/{listing_id}"))
    if user is None:
        return redirect(request, "/login?next=" + quote(nxt, safe="/?=&"))
    try:
        toggle_favorite(db, user, listing_id)
    except BusinessError as exc:
        return render(request, "error.html", exc.status_code, page_id="error", user=user, code=exc.status_code, message=exc.detail)
    return redirect(request, nxt)


def _avatar_bytes(user: User) -> bytes | None:
    blob = user.avatar_bytes
    if not blob:
        return None
    if isinstance(blob, bytes):
        return blob
    return bytes(blob)


@router.get("/users/{user_id}/avatar", include_in_schema=False)
def user_avatar(user_id: int, request: Request, db: Session = Depends(get_db)):
    seller = db.get(User, user_id)
    blob = None if seller is None or not seller.avatar_content_type else _avatar_bytes(seller)
    if seller is None or blob is None or not seller.avatar_content_type:
        viewer = load_user(request, db)
        return render(request, "error.html", 404, page_id="error", user=viewer, code=404, message="Аватар не найден")
    etag = f'"{avatar_etag(blob)}"'
    headers = {"Cache-Control": "public, max-age=86400", "ETag": etag}
    incoming = request.headers.get("if-none-match")
    if incoming and etag in {part.strip() for part in incoming.split(",")}:
        return Response(status_code=304, headers=headers)
    return Response(content=blob, media_type=seller.avatar_content_type, headers=headers)


@router.get("/users/{user_id}", include_in_schema=False)
def seller_page(user_id: int, request: Request, db: Session = Depends(get_db)):
    viewer = load_user(request, db)
    seller = db.get(User, user_id)
    if seller is None:
        return render(request, "error.html", 404, page_id="error", user=viewer, code=404, message=USER_NOT_FOUND)
    watching = watching_ids(db, viewer)
    return render(
        request,
        "seller.html",
        page_id="seller",
        user=viewer,
        seller=seller_public(seller, viewer),
        listings=_cards(db, seller_listings(db, seller.id), viewer),
        lots=[lot_public(row, viewer, watching) for row in seller_lots(db, seller.id)],
    )


@router.get("/admin/listings", include_in_schema=False)
def admin_listings_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _admin_only(request, user)
    if bounced:
        return bounced
    try:
        query = parse_listing_query(dict(request.query_params), manage=True)
    except BusinessError as exc:
        return render(
            request,
            "admin_listings.html",
            exc.status_code,
            page_id="admin-listings",
            user=user,
            listings=[],
            total=0,
            q=str(request.query_params.get("q") or ""),
            status=str(request.query_params.get("status") or "all"),
            page=1,
            prev_url="",
            next_url="",
            errors=exc.fields,
        )
    items, total, pages = search_listings(db, query, manage=True)
    return render(
        request,
        "admin_listings.html",
        page_id="admin-listings",
        user=user,
        listings=_cards(db, items, user),
        total=total,
        q=query.q,
        status=query.status,
        page=query.page,
        prev_url=_href(query, query.page - 1, "/admin/listings") if query.page > 1 else "",
        next_url=_href(query, query.page + 1, "/admin/listings") if pages and query.page < pages else "",
        errors={},
    )


@router.post("/admin/listings/{listing_id}/archive", include_in_schema=False)
async def admin_archive(listing_id: int, request: Request, db: Session = Depends(get_db)):
    return await _status_post(listing_id, "archived", request, db, admin=True)


@router.post("/admin/listings/{listing_id}/sold", include_in_schema=False)
async def admin_sold(listing_id: int, request: Request, db: Session = Depends(get_db)):
    return await _status_post(listing_id, "sold", request, db, admin=True)


@router.post("/admin/listings/{listing_id}/activate", include_in_schema=False)
async def admin_activate(listing_id: int, request: Request, db: Session = Depends(get_db)):
    return await _status_post(listing_id, "active", request, db, admin=True)


@router.post("/admin/listings/{listing_id}/delete", include_in_schema=False)
async def admin_delete(listing_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = _admin_only(request, user)
    if bounced:
        return bounced
    data, _files = await read_body_files(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        delete_listing(db, user, listing_id, admin=True)
    except BusinessError as exc:
        return render(request, "error.html", exc.status_code, page_id="error", user=user, code=exc.status_code, message=exc.detail)
    return redirect(request, "/admin/listings", flash="Объявление удалено")
