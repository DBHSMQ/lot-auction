from io import BytesIO

from PIL import Image

from app import texts
from app.models import User
from app.services.images import solid_png
from app.services.seed import AVATAR_COLORS, PHONES
from app.validators import validate_phone
from tests.conftest import auth_headers, csrf


def _reset(client):
    response = client.post("/api/testing/reset")
    assert response.status_code == 200, response.text


def _login(client, email="user1@test.local", password="User12345"):
    response = client.post(
        "/api/auth/login",
        headers=auth_headers(client),
        json={"email": email, "password": password},
    )
    assert response.status_code == 200, response.text


def _jpeg(width: int, height: int, color=(20, 40, 80)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def _webp() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (24, 10), (4, 80, 40)).save(buffer, format="WEBP")
    return buffer.getvalue()


def test_phone_normalization():
    assert validate_phone("8 (999) 123-45-67") == ("+79991234567", None)
    assert validate_phone("+7 999 123-45-67") == ("+79991234567", None)
    assert validate_phone("89991234567") == ("+79991234567", None)
    assert validate_phone("9991234567") == ("+79991234567", None)
    assert validate_phone("") == (None, None)
    assert validate_phone("   ") == (None, None)
    assert validate_phone(None) == (None, None)
    assert validate_phone("123")[1] == texts.PHONE_RULES
    assert validate_phone("abcdefghij")[1] == texts.PHONE_RULES
    assert validate_phone("+1 202 555 0143")[1] == texts.PHONE_RULES


def test_profile_form_and_api(client, db):
    _reset(client)
    _login(client)
    page = client.get("/profile")
    assert page.status_code == 200
    for testid in (
        "profile-form",
        "profile-phone",
        "profile-email",
        "profile-name",
        "profile-contact-email",
        "profile-avatar-input",
        "profile-avatar-preview",
        "profile-avatar-delete",
        "profile-save",
        "profile-email-hint",
        "profile-contact-hint",
    ):
        assert f'data-testid="{testid}"' in page.text
    assert PHONES["user1@test.local"] in page.text
    assert 'data-testid="nav-avatar"' in page.text
    token = csrf(client)
    invalid = client.post(
        "/profile",
        headers={"X-CSRF-Token": token},
        data={
            "csrf_token": token,
            "display_name": "Анна Ковалёва",
            "phone": "12",
            "email": "user1@test.local",
            "contact_email": "not-an-email",
            "current_password": "",
            "new_password": "",
        },
    )
    assert invalid.status_code == 422
    assert 'data-testid="error-phone"' in invalid.text
    assert 'data-testid="error-contact_email"' in invalid.text
    assert 'src="/users/2/avatar"' in page.text

    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["user"]["phone"] == PHONES["user1@test.local"]
    assert me.json()["user"]["email"] == "user1@test.local"
    assert me.json()["user"]["avatar_url"] == "/users/2/avatar"

    guest = client.get("/api/me")
    client.cookies.clear()
    guest = client.get("/api/me")
    assert guest.status_code == 401

    _login(client)
    headers = auth_headers(client)
    bad = client.patch("/api/me", headers=headers, json={"display_name": "Анна Ковалёва", "phone": "12345"})
    assert bad.status_code == 422
    assert bad.json()["fields"]["phone"] == texts.PHONE_RULES

    saved = client.patch(
        "/api/me",
        headers=headers,
        json={"display_name": "Анна К", "phone": "8 (999) 123-45-67", "contact_email": "anna.public@test.local"},
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()["user"]
    assert body["display_name"] == "Анна К"
    assert body["phone"] == "+79991234567"
    assert body["contact_email"] == "anna.public@test.local"
    assert body["email"] == "user1@test.local"

    taken = client.patch(
        "/api/me",
        headers=headers,
        json={"display_name": "Анна К", "email": "user2@test.local"},
    )
    assert taken.status_code == 409
    assert taken.json()["fields"]["email"] == texts.EMAIL_TAKEN

    renamed = client.patch(
        "/api/me",
        headers=headers,
        json={"display_name": "Анна К", "email": "anna.new@test.local"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["user"]["email"] == "anna.new@test.local"
    client.post("/api/auth/logout", headers=headers)
    _login(client, "anna.new@test.local")
    assert client.get("/api/me").json()["user"]["phone"] == "+79991234567"

    db.expire_all()
    other = db.query(User).filter(User.email == "user2@test.local").one()
    assert other.phone == PHONES["user2@test.local"]
    assert other.display_name == "Борис Левин"


def test_avatar_type_size_and_ownership(client, db):
    _reset(client)
    _login(client)
    headers = auth_headers(client)
    png = solid_png(40, 12, (200, 20, 20))
    uploaded = client.post(
        "/api/me/avatar",
        headers=headers,
        files={"avatar": ("face.png", png, "image/png")},
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["user"]["avatar_url"] == "/users/2/avatar"
    image = client.get("/users/2/avatar")
    assert image.status_code == 200
    assert image.headers["content-type"].startswith("image/jpeg")
    assert "max-age=86400" in image.headers["cache-control"]
    assert image.headers["etag"]
    opened = Image.open(BytesIO(image.content))
    assert opened.size == (256, 256)
    cached = client.get("/users/2/avatar", headers={"If-None-Match": image.headers["etag"]})
    assert cached.status_code == 304

    jpeg = client.post(
        "/api/me/avatar",
        headers=headers,
        files={"avatar": ("face.jpg", _jpeg(300, 120), "image/jpeg")},
    )
    assert jpeg.status_code == 200
    webp = client.post(
        "/api/me/avatar",
        headers=headers,
        files={"avatar": ("face.webp", _webp(), "image/webp")},
    )
    assert webp.status_code == 200
    assert Image.open(BytesIO(client.get("/users/2/avatar").content)).size == (256, 256)

    gif = client.post(
        "/api/me/avatar",
        headers=headers,
        files={"avatar": ("anim.gif", b"GIF89a" + b"\x00" * 32, "image/gif")},
    )
    assert gif.status_code == 422
    assert gif.json()["fields"]["avatar"] == texts.AVATAR_TYPE
    text = client.post(
        "/api/me/avatar",
        headers=headers,
        files={"avatar": ("note.txt", b"not an image", "text/plain")},
    )
    assert text.status_code == 422
    huge = b"\xff\xd8\xff" + b"0" * (5 * 1024 * 1024)
    oversized = client.post(
        "/api/me/avatar",
        headers=headers,
        files={"avatar": ("big.jpg", huge, "image/jpeg")},
    )
    assert oversized.status_code == 422
    assert oversized.json()["fields"]["avatar"] == texts.AVATAR_SIZE

    own = client.get("/users/2/avatar").content
    client.post("/api/auth/logout", headers=headers)
    _login(client, "user2@test.local")
    headers = auth_headers(client)
    other_upload = client.post(
        "/api/me/avatar",
        headers=headers,
        files={"avatar": ("other.png", solid_png(8, 8, (1, 2, 3)), "image/png")},
    )
    assert other_upload.status_code == 200
    assert other_upload.json()["user"]["id"] == 3
    assert client.get("/users/2/avatar").content == own
    removed = client.delete("/api/me/avatar", headers=headers)
    assert removed.status_code == 200
    assert removed.json()["user"]["avatar_url"] is None
    assert client.get("/users/3/avatar").status_code == 404
    assert client.get("/users/2/avatar").status_code == 200

    client.cookies.clear()
    assert client.post("/api/me/avatar", files={"avatar": ("x.png", png, "image/png")}).status_code == 401
    assert client.delete("/api/me/avatar").status_code == 401

    db.expire_all()
    anna = db.query(User).filter(User.id == 2).one()
    boris = db.query(User).filter(User.id == 3).one()
    admin = db.query(User).filter(User.id == 1).one()
    assert anna.avatar_bytes
    assert anna.avatar_content_type == "image/jpeg"
    assert boris.avatar_bytes is None
    assert admin.avatar_content_type is None
    assert admin.phone == PHONES["admin@test.local"]
    assert "admin@test.local" not in AVATAR_COLORS
    assert "user1@test.local" in AVATAR_COLORS


def test_seller_hides_contacts_and_links_avatar(client):
    _reset(client)
    guest = client.get("/users/2")
    assert guest.status_code == 200
    assert 'data-testid="seller-page"' in guest.text
    assert 'data-testid="seller-since"' in guest.text
    assert 'data-testid="seller-avatar"' in guest.text
    assert "Войдите, чтобы увидеть контакты" in guest.text
    assert "user1@test.local" not in guest.text
    assert PHONES["user1@test.local"] not in guest.text
    assert "+7 903" not in guest.text
    api_guest = client.get("/api/users/2").json()
    assert api_guest["user"]["email"] is None
    assert api_guest["user"]["phone"] is None
    assert api_guest["user"]["avatar_url"] == "/users/2/avatar"
    assert any(row["title"].startswith("Toyota Camry") for row in api_guest["listings"])
    assert any(row["title"].startswith("Зенит") for row in api_guest["lots"])

    plain = client.get("/users/6")
    assert 'data-testid="seller-avatar"' in plain.text
    assert 'src="/users/6/avatar"' not in plain.text
    assert 'data-testid="seller-lots-empty"' in plain.text

    _login(client, "user2@test.local")
    owner = client.get("/users/2")
    assert 'data-testid="seller-email"' in owner.text
    assert "user1@test.local" in owner.text
    assert f'data-phone="{PHONES["user1@test.local"]}"' in owner.text
    assert 'data-testid="contact-login"' not in owner.text
    visible = client.get("/api/users/2").json()["user"]
    assert visible["email"] == "user1@test.local"
    assert visible["phone"] == PHONES["user1@test.local"]

    _login(client)
    headers = auth_headers(client)
    client.patch(
        "/api/me",
        headers=headers,
        json={"display_name": "Анна Ковалёва", "contact_email": "anna.public@test.local"},
    )
    client.post("/api/auth/logout", headers=headers)
    guest_after = client.get("/users/2")
    assert "anna.public@test.local" not in guest_after.text
    assert "user1@test.local" not in guest_after.text
    _login(client, "user2@test.local")
    shown = client.get("/users/2")
    assert "anna.public@test.local" in shown.text
    assert shown.text.count("user1@test.local") == 0

    listing = client.get("/listings/1")
    assert 'data-testid="seller-name"' in listing.text
    assert 'href="/users/2"' in listing.text
    assert 'data-testid="seller-avatar"' in listing.text
    assert 'src="/users/2/avatar"' in listing.text
    lot = client.get("/lots/1")
    assert 'data-testid="lot-owner"' in lot.text
    assert 'href="/users/2"' in lot.text
    assert 'data-testid="lot-owner-avatar"' in lot.text

    _login(client)
    messages = client.get("/messages")
    assert 'data-testid="conversation-avatar"' in messages.text
    assert 'src="/users/11/avatar"' in messages.text
    conversation_id = client.get("/api/conversations").json()["items"][0]["id"]
    chat = client.get(f"/messages/{conversation_id}")
    assert 'data-testid="chat-avatar"' in chat.text
    assert 'data-testid="chat-peer"' in chat.text
    assert 'href="/users/11"' in chat.text
    assert 'data-testid="message-avatar"' in chat.text

    spec = client.get("/openapi.json").json()["paths"]
    for path in ("/api/me", "/api/me/avatar", "/api/users/{user_id}"):
        assert path in spec
    assert "get" in spec["/api/me"]
    assert "patch" in spec["/api/me"]
    assert "post" in spec["/api/me/avatar"]
    assert "delete" in spec["/api/me/avatar"]
    assert "ProfileWrite" in client.get("/openapi.json").json()["components"]["schemas"]
