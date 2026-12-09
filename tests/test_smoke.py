from datetime import datetime, timedelta, timezone

from app import clock, texts
from app.config import get_settings, normalize_database_url
from app.models import User, UserSession, WatchItem
from app.security import hash_password, slugify
from tests.conftest import admin_password, auth_headers, csrf


def test_database_url_normalization():
    assert normalize_database_url("postgres://lot:lot@db/lot") == "postgresql+psycopg://lot:lot@db/lot"
    assert normalize_database_url("postgresql://lot@db/lot") == "postgresql+psycopg://lot@db/lot"
    assert normalize_database_url("sqlite:///./data/lot.db") == "sqlite:///./data/lot.db"


def test_slugify_russian_names():
    assert slugify("Электроника") == "elektronika"
    assert slugify("Дом и сад") == "dom-i-sad"
    assert slugify("Коллекционирование") == "kollektsionirovanie"


def test_health_and_rules(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["database"] == "ok"
    home = client.get("/")
    assert '<a class="logo" href="/" data-testid="site-logo">' in home.text
    assert 'data-testid="nav-post-menu"' in home.text
    assert 'data-testid="nav-login"' in home.text
    assert 'data-testid="nav-user-menu"' not in home.text
    assert 'src="/static/logo.svg"' in home.text
    assert 'alt="Лот"' in home.text
    assert 'href="/static/favicon.ico"' in home.text
    assert 'href="/static/favicon-32.png"' in home.text
    assert 'href="/static/apple-touch-icon.png"' in home.text
    root_icon = client.get("/favicon.ico")
    assert root_icon.status_code == 200
    assert root_icon.content[:4] == b"\x00\x00\x01\x00" or len(root_icon.content) > 100
    for path in ("/static/logo.svg", "/static/favicon.ico", "/static/favicon-32.png", "/static/apple-touch-icon.png", "/static/og-image.png"):
        asset = client.get(path)
        assert asset.status_code == 200, path
        assert len(asset.content) > 100
    page = client.get("/rules")
    assert page.status_code == 200
    assert 'data-testid="rule-price"' in page.text
    assert "10 000 000" in page.text
    assert 'data-testid="rule-duration"' in page.text
    assert "720" in page.text
    missing = client.get("/net-takoy-stranitsy")
    assert missing.status_code == 404
    assert 'data-testid="error-page"' in missing.text


def test_register_validation_and_login(client, db):
    headers = auth_headers(client)
    short = client.post(
        "/api/auth/register",
        headers=headers,
        json={"email": "ann@test.local", "password": "Abcdef1", "display_name": "Анна"},
    )
    assert short.status_code == 422
    assert short.json()["fields"]["password"] == texts.PASSWORD_RULES

    created = client.post(
        "/api/auth/register",
        headers=headers,
        json={
            "email": "Ann@test.local",
            "password": "Abcdefg1",
            "display_name": "Анна",
            "role": "admin",
        },
    )
    assert created.status_code == 201
    body = created.json()["user"]
    assert body["email"] == "ann@test.local"
    assert body["role"] == "user"
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["display_name"] == "Анна"

    duplicate = client.post(
        "/api/auth/register",
        headers=headers,
        json={"email": "ann@test.local", "password": "Abcdefg1", "display_name": "Другая"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "email_taken"

    client.post("/api/auth/logout", headers=headers)
    assert client.get("/api/auth/me").status_code == 401
    assert db.query(UserSession).count() == 0

    page = client.post("/login", data={"csrf_token": csrf(client), "email": "", "password": ""})
    assert page.status_code == 422
    assert 'data-testid="error-email"' in page.text
    assert 'data-testid="error-password"' in page.text


def test_login_rate_limit_and_blocked(client, db, monkeypatch):
    moment = datetime(2026, 11, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: moment)
    user = User(
        email="blocked@test.local",
        password_hash=hash_password("User12345"),
        display_name="Глеб",
        role="user",
        is_blocked=False,
        created_at=moment,
    )
    db.add(user)
    db.commit()
    headers = auth_headers(client)
    for _ in range(5):
        failed = client.post(
            "/api/auth/login",
            headers=headers,
            json={"email": "blocked@test.local", "password": "wrong-pass"},
        )
        assert failed.status_code == 401
    limited = client.post(
        "/api/auth/login",
        headers=headers,
        json={"email": "blocked@test.local", "password": "User12345"},
    )
    assert limited.status_code == 429
    assert limited.json()["code"] == "login_rate_limited"
    assert "Retry-After" in limited.headers

    later = moment + timedelta(minutes=16)
    monkeypatch.setattr(clock, "now", lambda: later)
    user.is_blocked = True
    db.commit()
    blocked = client.post(
        "/api/auth/login",
        headers=headers,
        json={"email": "blocked@test.local", "password": "User12345"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == texts.LOGIN_BLOCKED
    wrong = client.post(
        "/api/auth/login",
        headers=headers,
        json={"email": "blocked@test.local", "password": "nope-pass"},
    )
    assert wrong.status_code == 401


def test_csrf_required(client):
    client.cookies.clear()
    response = client.post(
        "/api/auth/login",
        json={"email": "ann@test.local", "password": "User12345"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "csrf"


def _user(db, email, role="user", password="User12345", name="Анна"):
    user = User(
        email=email,
        password_hash=hash_password(password),
        display_name=name,
        role=role,
        is_blocked=False,
        created_at=datetime.now(timezone.utc),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _login(client, email, password="User12345"):
    response = client.post(
        "/api/auth/login",
        headers=auth_headers(client),
        json={"email": email, "password": password},
    )
    assert response.status_code == 200, response.text
    return response


def _category(client, name="Книги"):
    created = client.post("/api/admin/categories", headers=auth_headers(client), json={"name": name})
    assert created.status_code == 200, created.text
    return created.json()


def test_lot_boundaries_bids_and_watch(client, db):
    admin = _user(db, "admin@test.local", role="admin", password=admin_password(), name="Администратор")
    owner = _user(db, "user1@test.local", name="Анна Ковалёва")
    bidder = _user(db, "user2@test.local", name="Борис Левин")
    _login(client, admin.email, admin_password())
    category = _category(client)
    client.post("/api/auth/logout", headers=auth_headers(client))

    _login(client, owner.email)
    headers = auth_headers(client)
    too_short = client.post(
        "/api/lots",
        headers=headers,
        json={
            "title": "Аб",
            "description": "Слишком коротко",
            "category_id": category["id"],
            "start_price": 0,
            "bid_step": 1,
            "duration_hours": 0,
        },
    )
    assert too_short.status_code == 422
    assert too_short.json()["fields"]["title"] == texts.TITLE_RULES
    assert too_short.json()["fields"]["start_price"] == texts.PRICE_RULES

    created = client.post(
        "/api/lots",
        headers=headers,
        json={
            "title": "Абв",
            "description": "Описание лота достаточно длинное.",
            "category_id": category["id"],
            "start_price": 100,
            "bid_step": 100,
            "duration_hours": 1,
        },
    )
    assert created.status_code == 200, created.text
    lot_id = created.json()["id"]
    assert created.json()["min_bid"] == 200

    own = client.post("/api/lots/%s/bids" % lot_id, headers=headers, json={"amount": 200})
    assert own.status_code == 400
    assert own.json()["code"] == "bid_own_lot"
    watch_own = client.post(f"/api/watchlist/{lot_id}", headers=headers)
    assert watch_own.status_code == 400
    assert watch_own.json()["code"] == "watch_own_lot"

    poisoned = client.post(
        "/api/lots",
        headers=headers,
        files={"image": ("fake.png", b"not-a-png", "image/png")},
        data={
            "title": "С картинкой",
            "description": "Описание лота достаточно длинное.",
            "category_id": str(category["id"]),
            "start_price": "100",
            "bid_step": "10",
            "duration_hours": "2",
            "csrf_token": headers["X-CSRF-Token"],
        },
    )
    assert poisoned.status_code == 422
    assert poisoned.json()["fields"]["image"] == texts.IMAGE_TYPE

    client.post("/api/auth/logout", headers=headers)
    _login(client, bidder.email)
    headers = auth_headers(client)
    low = client.post(f"/api/lots/{lot_id}/bids", headers=headers, json={"amount": 199})
    assert low.status_code == 400
    assert low.json()["code"] == "bid_too_low"
    assert low.json()["meta"]["min_bid"] == 200
    placed = client.post(f"/api/lots/{lot_id}/bids", headers=headers, json={"amount": 200})
    assert placed.status_code == 200, placed.text
    assert placed.json()["lot"]["current_price"] == 200
    assert placed.json()["lot"]["bids"][0]["bidder_name"] == "Борис Левин"
    watched = client.post(f"/api/watchlist/{lot_id}", headers=headers)
    assert watched.json()["watching"] is True
    again = client.post(f"/api/watchlist/{lot_id}", headers=headers)
    assert again.json()["watching"] is True
    assert db.query(WatchItem).count() == 1

    client.post("/api/auth/logout", headers=headers)
    _login(client, owner.email)
    headers = auth_headers(client)
    locked = client.patch(
        f"/api/lots/{lot_id}",
        headers=headers,
        json={"start_price": 150, "bid_step": 100, "duration_hours": 1},
    )
    assert locked.status_code == 409
    assert locked.json()["code"] == "lot_has_bids"
    renamed = client.patch(f"/api/lots/{lot_id}", headers=headers, json={"title": "Новое имя"})
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Новое имя"
    removed = client.delete(f"/api/lots/{lot_id}", headers=headers)
    assert removed.status_code == 409

    expired = client.post(f"/api/testing/lots/{lot_id}/expire")
    assert expired.status_code == 200
    assert expired.json()["status"] == "finished"
    client.post("/api/auth/logout", headers=headers)
    _login(client, bidder.email)
    late = client.post(f"/api/lots/{lot_id}/bids", headers=auth_headers(client), json={"amount": 400})
    assert late.status_code == 400
    assert late.json()["code"] == "lot_finished"


def test_seed_catalog_and_admin(client, db):
    reset = client.post("/api/testing/reset")
    assert reset.status_code == 200
    snap = client.get("/api/testing/snapshot").json()
    emails = [row["email"] for row in snap["users"]]
    assert emails[:4] == [
        "admin@test.local",
        "user1@test.local",
        "user2@test.local",
        "blocked@test.local",
    ]
    assert emails[4:] == [f"seller{i}@test.local" for i in range(1, 9)]
    assert snap["users"][0]["id"] == 1
    assert len(snap["lots"]) == 16
    assert snap["lots"][0]["title"] == "Зенит-Е с объективом"
    assert snap["lots"][0]["current_price"] == 5750
    client.post("/api/testing/reset")
    again = client.get("/api/testing/snapshot").json()
    assert again["users"][0]["id"] == 1

    page = client.get("/auction")
    assert page.status_code == 200
    assert 'data-page="catalog"' in page.text
    assert "Cedar" in page.text
    assert 'data-testid="page-next"' in page.text
    second = client.get("/auction?page=2")
    assert "Зенит" in second.text
    found = client.get("/auction?q=зенит")
    assert found.text.count('data-testid="lot-card"') == 1
    electronics = next(row for row in snap["categories"] if row["slug"] == "elektronika")
    filtered = client.get(f"/auction?category={electronics['id']}")
    assert filtered.text.count('data-testid="lot-card"') == 3

    guest = client.get("/api/admin/users")
    assert guest.status_code == 401
    _login(client, "user1@test.local")
    forbidden = client.get("/api/admin/users")
    assert forbidden.status_code == 403
    client.post("/api/auth/logout", headers=auth_headers(client))
    _login(client, "admin@test.local", admin_password())
    headers = auth_headers(client)
    blocked = client.post("/api/admin/users/3/block", headers=headers)
    assert blocked.status_code == 200
    assert blocked.json()["user"]["is_blocked"] is True
    self_block = client.post("/api/admin/users/1/block", headers=headers)
    assert self_block.json()["code"] == "cannot_block_self"
    duplicate = client.post("/api/admin/categories", headers=headers, json={"name": "электроника"})
    assert duplicate.status_code == 409
    get_settings().enable_test_endpoints = False
    hidden = client.post("/api/testing/reset")
    assert hidden.status_code == 404
    get_settings().enable_test_endpoints = True


def test_profile_delay(client, db, monkeypatch):
    owner = _user(db, "user1@test.local")
    _login(client, owner.email)
    delays = {"value": 0}

    async def fast():
        delays["value"] += 1

    monkeypatch.setattr("app.routers.api.apply_profile_delay", fast)
    response = client.patch(
        "/api/users/me",
        headers=auth_headers(client),
        json={"display_name": "Анна Л"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["user"]["display_name"] == "Анна Л"
    assert delays["value"] == 1


def test_alembic_upgrade(tmp_path):
    import os
    import subprocess
    import sys

    url = f"sqlite:///{tmp_path / 'migrated.db'}"
    env = os.environ.copy()
    env["DATABASE_URL"] = url
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(__import__("pathlib").Path(__file__).resolve().parents[1]),
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    from sqlalchemy import create_engine, inspect

    names = set(inspect(create_engine(url)).get_table_names())
    assert {
        "users",
        "lots",
        "bids",
        "watchlist",
        "categories",
        "lot_images",
        "sessions",
        "listings",
        "listing_categories",
        "listing_images",
        "listing_favorites",
        "conversations",
        "messages",
        "admin_files",
        "admin_folders",
        "admin_file_chunks",
    } <= names
    file_columns = {column["name"] for column in inspect(create_engine(url)).get_columns("admin_files")}
    assert "folder_id" in file_columns
    assert "data" not in file_columns
    assert "ready" in file_columns
