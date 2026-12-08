from app import texts
from app.constants import MESSAGE_MAX
from tests.conftest import admin_password, auth_headers


def _reset(client):
    assert client.post("/api/testing/reset").status_code == 200


def _login(client, email, password="User12345"):
    response = client.post(
        "/api/auth/login",
        headers=auth_headers(client),
        json={"email": email, "password": password},
    )
    assert response.status_code == 200, response.text
    return response


def test_seed_messages_and_pages(client):
    _reset(client)
    _login(client, "user1@test.local")
    unread = client.get("/api/conversations/unread")
    assert unread.status_code == 200
    assert unread.json()["unread"] >= 1
    inbox = client.get("/api/conversations").json()["items"]
    corgi = next(row for row in inbox if "корги" in row["item_title"].lower())
    assert corgi["other_user_name"] == "Сергей Волков"
    assert corgi["unread"] >= 1
    page = client.get("/messages")
    assert 'data-page="messages"' in page.text
    assert 'data-testid="conversation-item"' in page.text
    assert 'data-testid="unread-badge"' in page.text
    assert 'data-testid="nav-messages"' in page.text
    thread = client.get(f"/messages/{corgi['id']}")
    assert 'data-testid="message-bubble"' in thread.text
    assert 'data-testid="message-input"' in thread.text
    assert 'data-testid="message-send"' in thread.text
    assert client.get("/api/conversations/unread").json()["unread"] == 0

    client.post("/api/auth/logout", headers=auth_headers(client))
    guest = client.get("/listings/28")
    assert 'data-testid="message-seller"' in guest.text
    bounced = client.post(
        "/listings/28/contact",
        data={"csrf_token": auth_headers(client)["X-CSRF-Token"]},
        follow_redirects=False,
    )
    assert bounced.status_code == 303
    assert bounced.headers["location"].startswith("/login")
    _login(client, "user1@test.local")
    owner = client.get("/listings/1")
    assert 'data-testid="message-seller"' not in owner.text


def test_message_access_send_and_validation(client, db):
    _reset(client)
    guest = client.post("/api/conversations", json={"listing_id": 2})
    assert guest.status_code == 401

    _login(client, "user1@test.local")
    headers = auth_headers(client)
    own = client.post("/api/conversations", headers=headers, json={"listing_id": 1})
    assert own.status_code == 400
    assert own.json()["code"] == "message_own_item"

    opened = client.post("/api/conversations", headers=headers, json={"listing_id": 2})
    assert opened.status_code == 200, opened.text
    conversation_id = opened.json()["conversation"]["id"]
    assert opened.json()["created"] is True
    again = client.post("/api/conversations", headers=headers, json={"listing_id": 2})
    assert again.json()["created"] is False
    assert again.json()["conversation"]["id"] == conversation_id

    empty = client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
        json={"text": "   "},
    )
    assert empty.status_code == 422
    assert empty.json()["fields"]["text"] == texts.MESSAGE_EMPTY
    too_long = client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
        json={"text": "а" * (MESSAGE_MAX + 1)},
    )
    assert too_long.status_code == 422
    assert too_long.json()["fields"]["text"] == texts.MESSAGE_TOO_LONG

    sent = client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
        json={"text": "Ещё актуален Solaris?"},
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["is_mine"] is True
    inbox = client.get("/api/conversations").json()["items"]
    solaris_row = next(row for row in inbox if row["id"] == conversation_id)
    assert solaris_row["unread"] == 0

    client.post("/api/auth/logout", headers=headers)
    _login(client, "seller3@test.local")
    forbidden = client.get(f"/api/conversations/{conversation_id}")
    assert forbidden.status_code == 403
    missing = client.get("/api/conversations/99999")
    assert missing.status_code == 404

    _login(client, "seller1@test.local")
    seller_headers = auth_headers(client)
    assert client.get("/api/conversations/unread").json()["unread"] >= 1
    history = client.get(f"/api/conversations/{conversation_id}/messages")
    assert history.status_code == 200
    assert any(row["text"] == "Ещё актуален Solaris?" for row in history.json()["items"])
    assert client.get("/api/conversations/unread").json()["unread"] == 0

    from app.models import User

    seller = db.query(User).filter(User.email == "seller1@test.local").one()
    seller.is_blocked = True
    db.commit()
    blocked = client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers=seller_headers,
        json={"text": "Не должно отправиться"},
    )
    assert blocked.status_code in {401, 403}
    client.cookies.clear()
    _login(client, "user1@test.local")
    final = client.get(f"/api/conversations/{conversation_id}/messages", headers=auth_headers(client))
    assert all(row["text"] != "Не должно отправиться" for row in final.json()["items"])


def test_admin_header_is_compact(client):
    _reset(client)
    _login(client, "admin@test.local", admin_password())
    page = client.get("/").text
    for testid in (
        "nav-listings",
        "nav-auction",
        "nav-messages",
        "nav-rules",
        "nav-post-menu",
        "nav-create-listing",
        "nav-create-lot",
        "nav-user-menu",
        "nav-user-menu-toggle",
        "nav-profile",
        "nav-my-listings",
        "nav-my-lots",
        "nav-my-bids",
        "nav-favorites",
        "nav-watchlist",
        "nav-admin",
        "nav-files",
        "nav-logout",
        "nav-user",
        "unread-badge",
    ):
        assert f'data-testid="{testid}"' in page
    assert 'aria-expanded="false"' in page
    assert "Администратор" in page


def test_openapi_lists_message_routes(client):
    spec = client.get("/openapi.json").json()
    paths = spec["paths"]
    for path in (
        "/api/conversations",
        "/api/conversations/unread",
        "/api/conversations/{conversation_id}",
        "/api/conversations/{conversation_id}/messages",
    ):
        assert path in paths
    assert "MessageWrite" in spec["components"]["schemas"]
