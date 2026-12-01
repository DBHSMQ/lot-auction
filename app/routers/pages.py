from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app import constants, texts
from app.config import get_settings
from app.constants import POLL_INTERVAL_MS
from app.database import get_db
from app.deps import load_user
from app.errors import BusinessError
from app.formatting import bids_label, format_dt, format_money, format_phone, format_remaining, initials
from app.models import Category
from app.present import bid_public, lot_public, user_public
from app.services.accounts import (
    apply_profile_delay,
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
)
from app.services.avatars import prepare_avatar, read_avatar_upload
from app.services.auction import (
    active_categories,
    delete_lot,
    finalize_expired,
    get_lot,
    my_bids,
    my_lots,
    my_watchlist,
    parse_catalog_query,
    place_bid,
    search_lots,
    toggle_watch,
    update_lot,
    watching_ids,
    winning_bid,
    create_lot,
)
from app.services.images import read_upload
from app.web import SESSION_COOKIE, enforce_csrf, parse_bool, read_body, redirect, safe_next

router = APIRouter()
ROOT = Path(__file__).resolve().parents[2]
templates = Jinja2Templates(directory=str(ROOT / "templates"))
templates.env.filters["money"] = format_money
templates.env.filters["when"] = format_dt
templates.env.filters["remaining"] = format_remaining
templates.env.filters["bids_label"] = bids_label
templates.env.filters["phone"] = format_phone
templates.env.filters["initials"] = initials


def render(request: Request, name: str, status_code: int = 200, **ctx):
    user = ctx.get("user")
    unread = ctx.get("unread_count")
    if unread is None and user is not None:
        from app.database import get_sessionmaker
        from app.services.messages import unread_count

        extra = get_sessionmaker()()
        try:
            unread = unread_count(extra, user)
        finally:
            extra.close()
    context = {
        "request": request,
        "csrf_token": getattr(request.state, "csrf_token", ""),
        "flash": getattr(request.state, "flash", None),
        "user": user,
        "page_id": ctx.get("page_id", ""),
        "poll_ms": POLL_INTERVAL_MS,
        "unread_count": unread or 0,
    }
    context.update(ctx)
    if ctx.get("unread_count") is None:
        context["unread_count"] = unread or 0
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def guest_redirect(request: Request, user):
    if user is not None:
        return None
    return redirect(request, "/login?next=" + quote(request.url.path, safe="/"))


def rules_rows() -> list[dict]:
    settings = get_settings()
    return [
        {"id": "rule-title", "label": "Название", "value": f"{constants.TITLE_MIN}–{constants.TITLE_MAX} символов"},
        {"id": "rule-description", "label": "Описание", "value": f"{constants.DESCRIPTION_MIN}–{constants.DESCRIPTION_MAX} символов"},
        {"id": "rule-price", "label": "Стартовая цена", "value": "1–10 000 000 ₽"},
        {"id": "rule-step", "label": "Шаг ставки", "value": "1–1 000 000 ₽ и не больше стартовой цены"},
        {"id": "rule-duration", "label": "Длительность", "value": f"{constants.DURATION_MIN_HOURS}–{constants.DURATION_MAX_HOURS} часов"},
        {"id": "rule-bid", "label": "Сумма ставки", "value": "1–100 000 000 ₽, не меньше текущей цены плюс шаг"},
        {"id": "rule-password", "label": "Пароль", "value": f"{constants.PASSWORD_MIN}–{constants.PASSWORD_MAX} символов, буква и цифра, без пробелов"},
        {"id": "rule-name", "label": "Имя", "value": f"{constants.NAME_MIN}–{constants.NAME_MAX} символов"},
        {"id": "rule-email", "label": "Email", "value": f"{constants.EMAIL_MIN}–{constants.EMAIL_MAX} символов, латиница"},
        {"id": "rule-login-limit", "label": "Лимит входа", "value": f"{constants.LOGIN_MAX_FAILURES} неудач за {constants.LOGIN_WINDOW_SECONDS // 60} минут"},
        {"id": "rule-image", "label": "Фото", "value": "JPEG, PNG или WebP, до 2 МБ"},
        {"id": "rule-avatar", "label": "Аватар", "value": "JPEG, PNG или WebP, до 5 МБ, квадрат 256 пикселей"},
        {"id": "rule-listing-price", "label": "Цена объявления", "value": "1–10 000 000 ₽"},
        {"id": "rule-listing-city", "label": "Город", "value": f"{constants.CITY_MIN}–{constants.CITY_MAX} символов"},
        {"id": "rule-listing-condition", "label": "Состояние", "value": "new или used"},
        {"id": "rule-listing-photos", "label": "Фото объявления", "value": f"до {constants.LISTING_PHOTOS_MAX}, каждое до 2 МБ"},
        {"id": "rule-page-size", "label": "Размер страницы", "value": str(settings.page_size)},
        {"id": "rule-delay", "label": "Задержка сохранения профиля", "value": f"{settings.profile_save_delay_ms} мс"},
    ]


def catalog_href(query, page: int) -> str:
    params = {"status": query.status, "sort": query.sort, "page": page}
    if query.q:
        params["q"] = query.q
    if query.category_id:
        params["category"] = query.category_id
    return "/auction?" + urlencode(params)


def lot_values(data: dict | None, lot: dict | None) -> dict:
    def pick(key: str, default: str = "") -> str:
        if data is not None and key in data and data[key] is not None:
            return str(data[key])
        if lot is not None and lot.get(key) is not None:
            return str(lot[key])
        return default

    return {
        "title": pick("title"),
        "description": pick("description"),
        "category_id": pick("category_id"),
        "start_price": pick("start_price"),
        "bid_step": pick("bid_step"),
        "duration_hours": pick("duration_hours"),
    }


def published_categories(db: Session, current_id: int | None = None) -> list[Category]:
    rows = active_categories(db)
    if current_id and all(row.id != current_id for row in rows):
        current = db.get(Category, current_id)
        if current is not None:
            rows.append(current)
    return rows


@router.get("/auction", include_in_schema=False)
def catalog_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    categories = active_categories(db)
    try:
        query = parse_catalog_query(dict(request.query_params))
    except BusinessError as exc:
        return render(
            request,
            "catalog.html",
            exc.status_code,
            page_id="catalog",
            user=user,
            lots=[],
            total=0,
            pages=0,
            query=None,
            categories=categories,
            errors=exc.fields,
            form_error=exc.detail,
            q=str(request.query_params.get("q") or ""),
            category_id=str(request.query_params.get("category") or ""),
            status=str(request.query_params.get("status") or "active"),
            sort=str(request.query_params.get("sort") or "newest"),
            page=1,
        )
    items, total, pages = search_lots(db, query)
    watching = watching_ids(db, user)
    lots = [lot_public(lot, user, watching) for lot in items]
    return render(
        request,
        "catalog.html",
        page_id="catalog",
        user=user,
        lots=lots,
        total=total,
        pages=pages,
        query=query,
        categories=categories,
        errors={},
        form_error="",
        q=query.q,
        category_id=str(query.category_id or ""),
        status=query.status,
        sort=query.sort,
        page=query.page,
        prev_url=catalog_href(query, query.page - 1) if query.page > 1 else "",
        next_url=catalog_href(query, query.page + 1) if pages and query.page < pages else "",
    )


@router.get("/rules", include_in_schema=False)
def rules_page(request: Request, db: Session = Depends(get_db)):
    return render(request, "rules.html", page_id="rules", user=load_user(request, db), rules=rules_rows())


@router.get("/login", include_in_schema=False)
def login_form(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    if user:
        return redirect(request, safe_next(request.query_params.get("next")))
    return render(
        request,
        "login.html",
        page_id="login",
        user=None,
        next_url=safe_next(request.query_params.get("next")),
        values={"email": ""},
        errors={},
        form_error="",
    )


@router.post("/login", include_in_schema=False)
async def login_submit(request: Request, db: Session = Depends(get_db)):
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        user = authenticate(db, data.get("email"), data.get("password"))
    except BusinessError as exc:
        return render(
            request,
            "login.html",
            exc.status_code,
            page_id="login",
            user=None,
            next_url=safe_next(str(data.get("next") or "")),
            values={"email": str(data.get("email") or "")},
            errors=exc.fields,
            form_error="" if exc.fields else exc.detail,
        )
    token = create_session(db, user)
    return redirect(request, safe_next(str(data.get("next") or "")), flash="Вы вошли", session_token=token)


@router.get("/register", include_in_schema=False)
def register_form(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    if user:
        return redirect(request, "/")
    return render(
        request,
        "register.html",
        page_id="register",
        user=None,
        values={"email": "", "display_name": ""},
        errors={},
        form_error="",
    )


@router.post("/register", include_in_schema=False)
async def register_submit(request: Request, db: Session = Depends(get_db)):
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        user = register_user(db, data.get("email"), data.get("password"), data.get("display_name"))
    except BusinessError as exc:
        return render(
            request,
            "register.html",
            exc.status_code,
            page_id="register",
            user=None,
            values={"email": str(data.get("email") or ""), "display_name": str(data.get("display_name") or "")},
            errors=exc.fields,
            form_error="" if exc.fields else exc.detail,
        )
    token = create_session(db, user)
    return redirect(request, "/", flash="Аккаунт создан", session_token=token)


@router.post("/logout", include_in_schema=False)
async def logout_submit(request: Request, db: Session = Depends(get_db)):
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    revoke_session(db, request.cookies.get(SESSION_COOKIE))
    request.state.drop_session = True
    return redirect(request, "/", flash="Вы вышли", variant="info", drop_session=True)


@router.get("/lots/new", include_in_schema=False)
def lot_new_form(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    return render(
        request,
        "lot_form.html",
        page_id="lot-new",
        user=user,
        mode="create",
        lot=None,
        values=lot_values(None, None),
        categories=published_categories(db),
        errors={},
        form_error="",
    )


@router.post("/lots/new", include_in_schema=False)
async def lot_new_submit(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    data, upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        image = await read_upload(upload)
        lot = create_lot(db, user, data, image)
    except BusinessError as exc:
        return render(
            request,
            "lot_form.html",
            exc.status_code,
            page_id="lot-new",
            user=user,
            mode="create",
            lot=None,
            values=lot_values(data, None),
            categories=published_categories(db),
            errors=exc.fields,
            form_error="" if exc.fields else exc.detail,
        )
    return redirect(request, f"/lots/{lot['id']}" if isinstance(lot, dict) else f"/lots/{lot.id}", flash="Лот опубликован")


@router.get("/lots/{lot_id}", include_in_schema=False)
def lot_page(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    lot = get_lot(db, lot_id)
    payload = lot_public(lot, user, watching_ids(db, user), winning_bid(db, lot))
    from app.services.auction import list_bids

    bids = [bid_public(row, user) for row in list_bids(db, lot.id)]
    return render(
        request,
        "lot.html",
        page_id="lot",
        user=user,
        lot=payload,
        bids=bids,
        bids_truncated=lot.bids_count > len(bids),
        bid_error="",
        errors={},
    )


@router.post("/lots/{lot_id}/bids", include_in_schema=False)
async def lot_bid_submit(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        place_bid(db, user, lot_id, data.get("amount"))
    except BusinessError as exc:
        lot = get_lot(db, lot_id)
        payload = lot_public(lot, user, watching_ids(db, user), winning_bid(db, lot))
        from app.services.auction import list_bids

        bids = [bid_public(row, user) for row in list_bids(db, lot.id)]
        return render(
            request,
            "lot.html",
            exc.status_code,
            page_id="lot",
            user=user,
            lot=payload,
            bids=bids,
            bids_truncated=lot.bids_count > len(bids),
            bid_error="" if exc.fields else exc.detail,
            errors=exc.fields,
            amount=str(data.get("amount") or ""),
        )
    return redirect(request, f"/lots/{lot_id}", flash="Ставка принята")


@router.get("/lots/{lot_id}/edit", include_in_schema=False)
def lot_edit_form(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    lot_row = get_lot(db, lot_id)
    if lot_row.owner_id != user.id:
        return render(request, "error.html", 403, page_id="error", user=user, code=403, message=texts.FORBIDDEN)
    if lot_row.status != "active":
        return render(request, "error.html", 409, page_id="error", user=user, code=409, message=texts.LOT_FINISHED_EDIT)
    payload = lot_public(lot_row, user, watching_ids(db, user))
    return render(
        request,
        "lot_form.html",
        page_id="lot-edit",
        user=user,
        mode="edit",
        lot=payload,
        values=lot_values(None, payload),
        categories=published_categories(db, payload["category_id"]),
        errors={},
        form_error="",
    )


@router.post("/lots/{lot_id}/edit", include_in_schema=False)
async def lot_edit_submit(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    data, upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        image = await read_upload(upload)
        lot = update_lot(db, user, lot_id, data, image)
    except BusinessError as exc:
        if exc.code in {"forbidden", "lot_finished", "not_found"} and not exc.fields:
            status = exc.status_code
            return render(request, "error.html", status, page_id="error", user=user, code=status, message=exc.detail)
        current = None
        try:
            current = lot_public(get_lot(db, lot_id), user, watching_ids(db, user))
        except BusinessError:
            current = None
        return render(
            request,
            "lot_form.html",
            exc.status_code,
            page_id="lot-edit",
            user=user,
            mode="edit",
            lot=current,
            values=lot_values(data, current),
            categories=published_categories(db, int(data["category_id"]) if str(data.get("category_id") or "").isdigit() else None),
            errors=exc.fields,
            form_error="" if exc.fields else exc.detail,
        )
    return redirect(request, f"/lots/{lot.id}", flash="Лот сохранён")


@router.post("/lots/{lot_id}/delete", include_in_schema=False)
async def lot_delete_submit(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        delete_lot(db, user, lot_id)
    except BusinessError as exc:
        return render(request, "error.html", exc.status_code, page_id="error", user=user, code=exc.status_code, message=exc.detail)
    return redirect(request, "/my/lots", flash="Лот удалён")


@router.post("/watchlist/{lot_id}/toggle", include_in_schema=False)
async def watch_toggle_submit(lot_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    data, _upload = await read_body(request)
    nxt = safe_next(str(data.get("next") or f"/lots/{lot_id}"))
    bounced = guest_redirect(request, user)
    if bounced:
        return redirect(request, "/login?next=" + quote(nxt, safe="/?=&"))
    enforce_csrf(request, data.get("csrf_token"))
    try:
        watching = toggle_watch(db, user, lot_id)
    except BusinessError as exc:
        return redirect(request, nxt, flash=exc.detail, variant="error")
    return redirect(request, nxt, flash="Добавлено в избранное" if watching else "Убрано из избранного")


def _profile_values(user, data: dict | None = None) -> dict:
    if data is None:
        return {
            "display_name": user.display_name,
            "phone": user.phone or "",
            "email": user.email,
            "contact_email": user.contact_email or "",
        }
    return {
        "display_name": str(data.get("display_name") or ""),
        "phone": str(data.get("phone") or ""),
        "email": str(data.get("email") or ""),
        "contact_email": str(data.get("contact_email") or ""),
    }


def _profile_page(request: Request, user, status_code: int = 200, errors=None, form_error: str = "", data: dict | None = None):
    return render(
        request,
        "profile.html",
        status_code,
        page_id="profile",
        user=user,
        profile=user_public(user),
        values=_profile_values(user, data),
        errors=errors or {},
        form_error=form_error,
        delay_ms=get_settings().profile_save_delay_ms,
    )


@router.get("/profile", include_in_schema=False)
def profile_form(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    return _profile_page(request, user)


@router.post("/profile", include_in_schema=False)
async def profile_submit(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    raw = await read_avatar_upload(data.pop("avatar", None))
    prepared = None
    if raw is not None:
        try:
            prepared = prepare_avatar(raw)
        except BusinessError as exc:
            return _profile_page(
                request,
                user,
                exc.status_code,
                errors=exc.fields,
                form_error="" if exc.fields else exc.detail,
                data=data,
            )
    await apply_profile_delay()
    try:
        update_profile(
            db,
            user,
            data.get("display_name"),
            data.get("current_password"),
            data.get("new_password"),
            phone=data["phone"] if "phone" in data else MISSING,
            email=data["email"] if "email" in data else MISSING,
            contact_email=data["contact_email"] if "contact_email" in data else MISSING,
        )
    except BusinessError as exc:
        return _profile_page(
            request,
            user,
            exc.status_code,
            errors=exc.fields,
            form_error="" if exc.fields else exc.detail,
            data=data,
        )
    if prepared is not None:
        user.avatar_bytes, user.avatar_content_type = prepared
        db.commit()
        db.refresh(user)
    return redirect(request, "/profile", flash="Профиль сохранён")


@router.get("/my/lots", include_in_schema=False)
def my_lots_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    watching = watching_ids(db, user)
    lots = [lot_public(lot, user, watching) for lot in my_lots(db, user)]
    return render(request, "my_lots.html", page_id="my-lots", user=user, lots=lots)


@router.get("/my/bids", include_in_schema=False)
def my_bids_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    items = []
    for row in my_bids(db, user):
        payload = bid_public(row, user)
        payload["lot_title"] = row.lot.title
        payload["lot_status"] = row.lot.status
        payload["winning"] = row.lot.bids_count > 0 and row.amount == row.lot.current_price
        items.append(payload)
    return render(request, "my_bids.html", page_id="my-bids", user=user, bids=items)


@router.get("/watchlist", include_in_schema=False)
def watchlist_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    watching = watching_ids(db, user)
    lots = [lot_public(lot, user, watching) for lot in my_watchlist(db, user)]
    return render(request, "watchlist.html", page_id="watchlist", user=user, lots=lots)


@router.get("/admin", include_in_schema=False)
def admin_home(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    if user.role != "admin":
        return render(request, "error.html", 403, page_id="error", user=user, code=403, message=texts.FORBIDDEN)
    finalize_expired(db)
    from app.models import Bid, Listing, Lot, User

    stats = {
        "users": db.query(User).count(),
        "lots": db.query(Lot).count(),
        "bids": db.query(Bid).count(),
        "active_lots": db.query(Lot).filter(Lot.status == "active").count(),
        "listings": db.query(Listing).count(),
        "active_listings": db.query(Listing).filter(Listing.status == "active").count(),
    }
    return render(request, "admin_home.html", page_id="admin", user=user, stats=stats)


@router.get("/admin/users", include_in_schema=False)
def admin_users_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    if user.role != "admin":
        return render(request, "error.html", 403, page_id="error", user=user, code=403, message=texts.FORBIDDEN)
    try:
        rows = list_users(db, request.query_params.get("q"))
    except BusinessError as exc:
        return render(
            request,
            "admin_users.html",
            exc.status_code,
            page_id="admin-users",
            user=user,
            users=[],
            q=str(request.query_params.get("q") or ""),
            errors=exc.fields,
        )
    return render(
        request,
        "admin_users.html",
        page_id="admin-users",
        user=user,
        users=[user_public(row) for row in rows],
        q=str(request.query_params.get("q") or ""),
        errors={},
    )


@router.post("/admin/users/{user_id}/block", include_in_schema=False)
async def admin_block(user_id: int, request: Request, db: Session = Depends(get_db)):
    return await _admin_block(user_id, True, request, db)


@router.post("/admin/users/{user_id}/unblock", include_in_schema=False)
async def admin_unblock(user_id: int, request: Request, db: Session = Depends(get_db)):
    return await _admin_block(user_id, False, request, db)


async def _admin_block(user_id: int, blocked: bool, request: Request, db: Session):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    if user.role != "admin":
        return render(request, "error.html", 403, page_id="error", user=user, code=403, message=texts.FORBIDDEN)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        set_blocked(db, user, user_id, blocked)
    except BusinessError as exc:
        return render(request, "error.html", exc.status_code, page_id="error", user=user, code=exc.status_code, message=exc.detail)
    return redirect(request, "/admin/users", flash="Пользователь заблокирован" if blocked else "Блокировка снята")


@router.get("/admin/categories", include_in_schema=False)
def admin_categories_page(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    if user.role != "admin":
        return render(request, "error.html", 403, page_id="error", user=user, code=403, message=texts.FORBIDDEN)
    rows = db.query(Category).order_by(Category.id.asc()).all()
    return render(
        request,
        "admin_categories.html",
        page_id="admin-categories",
        user=user,
        categories=rows,
        errors={},
        form_error="",
        name="",
    )


@router.post("/admin/categories", include_in_schema=False)
async def admin_category_create(request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    if user.role != "admin":
        return render(request, "error.html", 403, page_id="error", user=user, code=403, message=texts.FORBIDDEN)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        create_category(db, data.get("name"))
    except BusinessError as exc:
        rows = db.query(Category).order_by(Category.id.asc()).all()
        return render(
            request,
            "admin_categories.html",
            exc.status_code,
            page_id="admin-categories",
            user=user,
            categories=rows,
            errors=exc.fields,
            form_error="" if exc.fields else exc.detail,
            name=str(data.get("name") or ""),
        )
    return redirect(request, "/admin/categories", flash="Категория создана")


@router.post("/admin/categories/{category_id}/toggle", include_in_schema=False)
async def admin_category_toggle(category_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    if user.role != "admin":
        return render(request, "error.html", 403, page_id="error", user=user, code=403, message=texts.FORBIDDEN)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    active = parse_bool(data.get("is_active"))
    try:
        update_category(db, category_id, None, active if active is not None else True)
    except BusinessError as exc:
        return render(request, "error.html", exc.status_code, page_id="error", user=user, code=exc.status_code, message=exc.detail)
    return redirect(request, "/admin/categories", flash="Категория обновлена")


@router.post("/admin/categories/{category_id}/delete", include_in_schema=False)
async def admin_category_delete(category_id: int, request: Request, db: Session = Depends(get_db)):
    user = load_user(request, db)
    bounced = guest_redirect(request, user)
    if bounced:
        return bounced
    if user.role != "admin":
        return render(request, "error.html", 403, page_id="error", user=user, code=403, message=texts.FORBIDDEN)
    data, _upload = await read_body(request)
    enforce_csrf(request, data.get("csrf_token"))
    try:
        delete_category(db, category_id)
    except BusinessError as exc:
        return render(request, "error.html", exc.status_code, page_id="error", user=user, code=exc.status_code, message=exc.detail)
    return redirect(request, "/admin/categories", flash="Категория удалена")
