from app import texts
from app.services.images import solid_png
from app.services.listing_seed import LISTINGS
from tests.conftest import admin_password, auth_headers, csrf


def _reset(client):
    response = client.post("/api/testing/reset")
    assert response.status_code == 200, response.text
    return client.get("/api/testing/snapshot").json()


def _login(client, email="user1@test.local", password="User12345"):
    response = client.post(
        "/api/auth/login",
        headers=auth_headers(client),
        json={"email": email, "password": password},
    )
    assert response.status_code == 200, response.text


def _leaf(client, slug="knigi"):
    rows = client.get("/api/listing-categories").json()["items"]
    return next(row for row in rows if row["slug"] == slug)


def test_seed_keeps_auction_and_adds_listings(client):
    snap = _reset(client)
    emails = [row["email"] for row in snap["users"]]
    assert emails[:4] == [
        "admin@test.local",
        "user1@test.local",
        "user2@test.local",
        "blocked@test.local",
    ]
    assert emails[4:] == [f"seller{i}@test.local" for i in range(1, 9)]
    assert len(snap["lots"]) == 16
    assert snap["lots"][0]["title"] == "Зенит-Е с объективом"
    assert len(LISTINGS) >= 30
    assert len(snap["listings"]) == len(LISTINGS) == 36
    assert snap["listings"][0]["title"] == "Toyota Camry 2018, белый седан"
    camry = client.get("/api/listings/1").json()
    assert camry["image_url"].startswith("/static/seed/listings/")
    assert client.get(camry["image_url"]).status_code == 200
    zenit = client.get("/api/lots/1").json()
    assert zenit["image_url"].startswith("/static/seed/lots/")
    assert len(camry["image_urls"]) >= 2
    assert snap["listings"][0]["price"] == 1850000
    assert sum(row["status"] == "active" for row in snap["listings"]) == 32
    roots = [row for row in snap["listing_categories"] if row["parent_id"] is None]
    assert [row["name"] for row in roots] == [
        "Транспорт",
        "Недвижимость",
        "Электроника",
        "Личные вещи",
        "Для дома",
        "Хобби",
        "Животные",
        "Услуги",
    ]
    assert len(snap["listing_categories"]) == 32
    assert len(snap["favorites"]) == 6
    client.post("/api/testing/reset")
    again = client.get("/api/testing/snapshot").json()
    assert again["listings"][0]["id"] == 1
    assert again["lots"][0]["id"] == 1


def test_home_and_navigation(client):
    _reset(client)
    page = client.get("/")
    assert page.status_code == 200
    assert 'data-page="home"' in page.text
    assert 'data-testid="home-search-input"' in page.text
    assert 'data-testid="nav-listings"' in page.text
    assert 'data-testid="nav-auction"' in page.text
    assert page.text.count('data-testid="category-tile"') == 8
    assert 'data-slug="transport"' in page.text
    assert page.text.count('data-testid="listing-card"') == 8
    assert "Укладка ламината" in page.text
    assert 'data-testid="lot-card"' not in page.text
    auction = client.get("/auction")
    assert 'data-page="catalog"' in auction.text
    assert "Cedar" in auction.text


def test_search_filters_sort_and_pagination(client):
    _reset(client)
    stern = client.get("/api/listings", params={"q": "stern"})
    assert stern.status_code == 200
    body = stern.json()
    assert body["total"] == 1
    assert body["items"][0]["title"] == "Велосипед Stern Energy 26"
    assert body["items"][0]["city"] == "Санкт-Петербург"

    categories = client.get("/api/listing-categories").json()["items"]
    transport = next(row for row in categories if row["slug"] == "transport")
    scoped = client.get("/api/listings", params={"category": transport["id"]})
    assert scoped.json()["total"] == 5

    kazan = client.get("/api/listings", params={"city": "казань"})
    assert kazan.json()["total"] == 5
    assert {row["city"] for row in kazan.json()["items"]} == {"Казань"}

    priced = client.get("/api/listings", params={"price_from": 10000, "price_to": 20000})
    assert priced.json()["total"] == 6

    fresh = client.get("/api/listings", params={"condition": "new"})
    assert fresh.json()["total"] == 9

    sold = client.get("/api/listings", params={"status": "sold"})
    assert sold.json()["total"] == 2

    combined = client.get("/api/listings", params={"status": "all"})
    assert combined.json()["total"] == 34

    cheapest = client.get("/listings", params={"sort": "cheapest"})
    assert cheapest.status_code == 200
    prices = [int(part.split('"', 1)[0]) for part in cheapest.text.split('data-price="')[1:]]
    assert prices[:3] == [1500, 1600, 1800]
    newest = client.get("/listings")
    newest_prices = [int(part.split('"', 1)[0]) for part in newest.text.split('data-price="')[1:]]
    assert newest_prices[1] == 2800
    assert 'data-testid="listing-page-next"' in newest.text
    second = client.get("/listings?page=2")
    assert "Гитара Yamaha F310" in second.text
    assert 'data-total="32"' in newest.text

    bad = client.get("/listings?price_from=500&price_to=100")
    assert bad.status_code == 422
    assert 'data-testid="error-price_from"' in bad.text
    long_query = client.get("/api/listings", params={"q": "а" * 101})
    assert long_query.status_code == 422
    assert long_query.json()["fields"]["q"] == texts.SEARCH_TOO_LONG


def test_listing_crud_status_and_photos(client):
    _reset(client)
    guest = client.post("/api/listings", json={"title": "Книга"})
    assert guest.status_code == 401
    page = client.get("/listings/new", follow_redirects=False)
    assert page.status_code == 303
    assert page.headers["location"].startswith("/login")

    _login(client)
    headers = auth_headers(client)
    leaf = _leaf(client)
    parent = next(
        row for row in client.get("/api/listing-categories").json()["items"] if row["slug"] == "hobbi"
    )
    invalid = client.post(
        "/api/listings",
        headers=headers,
        json={
            "title": "Аб",
            "description": "коротко",
            "price": 0,
            "category_id": parent["id"],
            "city": "1",
            "condition": "broken",
        },
    )
    assert invalid.status_code == 422
    fields = invalid.json()["fields"]
    assert fields["title"] == texts.TITLE_RULES
    assert fields["price"] == texts.LISTING_PRICE_RULES
    assert fields["city"] == texts.CITY_RULES
    assert fields["condition"] == texts.CONDITION_RULES
    assert fields["category_id"] == texts.LISTING_LEAF

    created = client.post(
        "/api/listings",
        headers=headers,
        json={
            "title": "Словарь Даля",
            "description": "Репринт словаря Даля в четырёх томах, переплёт новый.",
            "price": 4500,
            "category_id": leaf["id"],
            "city": "Казань",
            "condition": "used",
        },
    )
    assert created.status_code == 200, created.text
    listing_id = created.json()["id"]
    assert created.json()["status"] == "active"
    assert created.json()["seller"]["email"] == "user1@test.local"

    poisoned = client.post(
        "/api/listings",
        headers=headers,
        files={"photos": ("fake.png", b"not-a-png", "image/png")},
        data={
            "title": "С картинкой",
            "description": "Описание объявления достаточно длинное.",
            "price": "1000",
            "category_id": str(leaf["id"]),
            "city": "Казань",
            "condition": "new",
            "csrf_token": headers["X-CSRF-Token"],
        },
    )
    assert poisoned.status_code == 422
    assert poisoned.json()["fields"]["photos"] == texts.IMAGE_TYPE

    png = solid_png(8, 8, (10, 20, 30))
    with_photo = client.post(
        "/api/listings",
        headers=headers,
        files={"photos": ("cover.png", png, "image/png")},
        data={
            "title": "Атлас железных дорог",
            "description": "Атлас железных дорог, обложка целая, страницы без пометок.",
            "price": "900",
            "category_id": str(leaf["id"]),
            "city": "Москва",
            "condition": "used",
            "csrf_token": headers["X-CSRF-Token"],
        },
    )
    assert with_photo.status_code == 200, with_photo.text
    assert with_photo.json()["photos_count"] == 1
    assert with_photo.json()["image_url"].startswith("/media/")

    renamed = client.patch(
        f"/api/listings/{listing_id}",
        headers=headers,
        json={"title": "Словарь Даля, комплект", "price": 4800},
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Словарь Даля, комплект"
    assert renamed.json()["price"] == 4800

    sold = client.post(f"/api/listings/{listing_id}/sold", headers=headers)
    assert sold.json()["status"] == "sold"
    archived = client.post(f"/api/listings/{listing_id}/archive", headers=headers)
    assert archived.json()["status"] == "archived"
    hidden = client.get(f"/api/listings/{listing_id}")
    assert hidden.status_code == 200
    client.post("/api/auth/logout", headers=headers)
    stranger = client.get(f"/api/listings/{listing_id}")
    assert stranger.status_code == 404

    _login(client, "user2@test.local")
    forbidden = client.patch(
        f"/api/listings/{listing_id}",
        headers=auth_headers(client),
        json={"title": "Чужое объявление"},
    )
    assert forbidden.status_code == 403
    client.post("/api/auth/logout", headers=auth_headers(client))

    _login(client)
    headers = auth_headers(client)
    active = client.post(f"/api/listings/{listing_id}/activate", headers=headers)
    assert active.json()["status"] == "active"
    removed = client.delete(f"/api/listings/{listing_id}", headers=headers)
    assert removed.status_code == 200
    assert client.get(f"/api/listings/{listing_id}").status_code == 404
    mine = client.get("/my/listings")
    assert 'data-page="my-listings"' in mine.text
    assert "Атлас железных дорог" in mine.text


def test_seller_sees_and_edits_own_items(client):
    _reset(client)
    _login(client, "seller1@test.local")
    headers = auth_headers(client)
    listings = client.get("/api/users/me/listings").json()["items"]
    titles = {row["title"] for row in listings}
    assert "Hyundai Solaris 2016, пробег 98 тысяч" in titles
    assert "Мотоцикл Honda CB 400" in titles
    assert "Toyota Camry 2018, белый седан" not in titles
    page = client.get("/my/listings")
    assert 'data-page="my-listings"' in page.text
    assert "Hyundai Solaris" in page.text
    lots = client.get("/api/users/me/lots").json()["items"]
    assert [row["title"] for row in lots] == ["Горный велосипед Trail 29"]
    assert "Trail 29" in client.get("/my/lots").text
    solaris = next(row for row in listings if "Solaris" in row["title"])
    edited = client.patch(
        f"/api/listings/{solaris['id']}",
        headers=headers,
        json={"city": "Казань"},
    )
    assert edited.status_code == 200
    assert edited.json()["is_mine"] is True
    client.post("/api/auth/logout", headers=headers)
    _login(client, "seller6@test.local")
    headers = auth_headers(client)
    own_lots = client.get("/api/users/me/lots").json()["items"]
    vase = next(row for row in own_lots if row["title"].startswith("Керамическая ваза"))
    removed = client.delete(f"/api/lots/{vase['id']}", headers=headers)
    assert removed.status_code == 200
    assert client.get(f"/api/lots/{vase['id']}").status_code == 404


def test_favorites_and_seller_contact(client):
    _reset(client)
    _login(client)
    headers = auth_headers(client)
    own = client.post("/api/favorites/1", headers=headers)
    assert own.status_code == 400
    assert own.json()["code"] == "favorite_own_listing"
    added = client.post("/api/favorites/2", headers=headers)
    assert added.json()["favorited"] is True
    again = client.post("/api/favorites/2", headers=headers)
    assert again.json()["favorited"] is True
    fav = client.get("/api/favorites").json()["items"]
    assert [row["id"] for row in fav].count(2) == 1
    toggled = client.post("/api/favorites/2/toggle", headers=headers)
    assert toggled.json()["favorited"] is False
    removed = client.delete("/api/favorites/4", headers=headers)
    assert removed.json()["favorited"] is False

    client.post("/api/auth/logout", headers=headers)
    guest = client.get("/users/2")
    assert 'data-page="seller"' in guest.text
    assert "user1@test.local" not in guest.text
    assert 'data-testid="contact-login"' in guest.text
    _login(client)
    owner = client.get("/users/3")
    assert "user2@test.local" in owner.text
    assert 'data-testid="seller-email"' in owner.text
    page = client.get("/favorites")
    assert 'data-page="favorites"' in page.text


def test_admin_moderates_listing(client):
    _reset(client)
    _login(client, "user1@test.local")
    forbidden = client.get("/api/admin/listings")
    assert forbidden.status_code == 403
    client.post("/api/auth/logout", headers=auth_headers(client))
    _login(client, "admin@test.local", admin_password())
    headers = auth_headers(client)
    archived = client.post(
        "/api/admin/listings/2/status",
        headers=headers,
        json={"status": "archived"},
    )
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"
    client.post("/api/auth/logout", headers=headers)
    assert client.get("/api/listings/2").status_code == 404
    _login(client, "admin@test.local", admin_password())
    headers = auth_headers(client)
    assert client.get("/api/listings/2").status_code == 200
    board = client.get("/admin/listings?status=archived")
    assert 'data-page="admin-listings"' in board.text
    assert 'data-listing-id="2"' in board.text
    restored = client.post(
        "/api/admin/listings/2/status",
        headers=headers,
        json={"status": "active"},
    )
    assert restored.json()["status"] == "active"
    deleted = client.delete("/api/admin/listings/2", headers=headers)
    assert deleted.status_code == 200
    assert client.get("/api/listings/2").status_code == 404


def test_openapi_lists_listing_endpoints(client):
    spec = client.get("/openapi.json").json()
    paths = spec["paths"]
    for path in (
        "/api/listings",
        "/api/listings/{listing_id}",
        "/api/listings/{listing_id}/sold",
        "/api/listings/{listing_id}/archive",
        "/api/listings/{listing_id}/activate",
        "/api/listing-categories",
        "/api/favorites",
        "/api/favorites/{listing_id}",
        "/api/favorites/{listing_id}/toggle",
        "/api/users/me/listings",
        "/api/users/{user_id}",
        "/api/admin/listings",
        "/api/admin/listings/{listing_id}/status",
        "/api/admin/listings/{listing_id}",
    ):
        assert path in paths
    assert "q" in paths["/api/listings"]["get"]["parameters"][0]["name"] or any(
        param["name"] == "q" for param in paths["/api/listings"]["get"]["parameters"]
    )
    assert "ListingWrite" in spec["components"]["schemas"]
    assert paths["/api/listings"]["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "ListingWrite"
    )
