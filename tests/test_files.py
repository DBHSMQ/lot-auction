import logging
from pathlib import Path
from urllib.parse import quote

from app.config import get_settings
from app.services.admin_account import admin_password as resolve_admin_password
from app.services.admin_account import reset_generated_admin_password, sync_admin
from app.services.seed import USERS
from tests.conftest import admin_password, auth_headers


def _reset(client):
    response = client.post("/api/testing/reset")
    assert response.status_code == 200, response.text


def _login(client, email="admin@test.local", password=None):
    response = client.post(
        "/api/auth/login",
        headers=auth_headers(client),
        json={"email": email, "password": admin_password() if password is None else password},
    )
    assert response.status_code == 200, response.text


def test_docs_do_not_publish_admin_password():
    root = Path(__file__).resolve().parents[1]
    for name in ("README.md", "PLAN.md", ".env.example", "fly.toml"):
        assert "Admin12345" not in (root / name).read_text(encoding="utf-8"), name
    assert all("Admin12345" not in str(row) for row in USERS)


def test_admin_password_comes_from_env(client, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "EnvOnly-99")
    get_settings.cache_clear()
    _reset(client)
    rejected = client.post(
        "/api/auth/login",
        headers=auth_headers(client),
        json={"email": "admin@test.local", "password": "Admin12345"},
    )
    assert rejected.status_code == 401
    _login(client, password="EnvOnly-99")
    assert client.get("/api/auth/me").json()["user"]["role"] == "admin"


def test_generated_admin_password_is_not_logged(client, db, monkeypatch, caplog):
    monkeypatch.setenv("ADMIN_PASSWORD", "")
    get_settings.cache_clear()
    reset_generated_admin_password()
    with caplog.at_level(logging.WARNING):
        generated = resolve_admin_password()
        assert resolve_admin_password() == generated
    assert generated
    assert generated not in caplog.text
    assert "Admin12345" not in caplog.text
    assert "сгенерирован" in caplog.text
    sync_admin(db)
    _login(client, password=generated)


def test_reset_token_and_files_survive_reset(client, monkeypatch):
    _reset(client)
    _login(client)
    headers = auth_headers(client)
    payload = b"keep-me"
    uploaded = client.post(
        "/api/admin/files",
        headers=headers,
        files={"files": ("keep.txt", payload, "text/plain")},
    )
    assert uploaded.status_code == 200, uploaded.text
    file_id = uploaded.json()["items"][0]["id"]

    monkeypatch.setenv("TEST_RESET_TOKEN", "reset-secret")
    get_settings.cache_clear()
    blocked = client.post("/api/testing/reset")
    assert blocked.status_code == 403
    assert blocked.json()["detail"]
    wrong = client.post("/api/testing/reset", headers={"X-Test-Token": "nope"})
    assert wrong.status_code == 403
    allowed = client.post("/api/testing/reset", headers={"X-Test-Token": "reset-secret"})
    assert allowed.status_code == 200

    _login(client)
    headers = auth_headers(client)
    listing = client.get("/api/admin/files", headers=headers)
    assert listing.status_code == 200
    assert any(row["id"] == file_id for row in listing.json()["items"])
    downloaded = client.get(f"/api/admin/files/{file_id}/download")
    assert downloaded.content == payload


def test_files_access_upload_download_quota(client, monkeypatch):
    _reset(client)
    guest_page = client.get("/admin/files", follow_redirects=False)
    assert guest_page.status_code == 303
    assert "/login" in guest_page.headers["location"]
    assert client.get("/api/admin/files").status_code == 401
    assert client.get("/api/admin/files/1/download").status_code == 401

    _login(client, "user1@test.local", "User12345")
    user_headers = auth_headers(client)
    assert client.get("/admin/files").status_code == 403
    assert client.get("/api/admin/files").status_code == 403
    forbidden = client.post(
        "/api/admin/files",
        headers=user_headers,
        files={"files": ("note.txt", b"no", "text/plain")},
    )
    assert forbidden.status_code == 403
    client.post("/api/auth/logout", headers=user_headers)

    _login(client)
    page = client.get("/admin/files")
    assert page.status_code == 200
    for testid in (
        "files-page",
        "files-dropzone",
        "files-input",
        "files-upload-progress",
        "files-list",
        "files-search",
        "files-total",
        "files-quota",
        "nav-files",
    ):
        assert f'data-testid="{testid}"' in page.text
    assert 'data-quota="3670016000"' in page.text
    assert "3500 МБ" in page.text
    assert 'href="/admin/files"' in page.text

    headers = auth_headers(client)
    payload = bytes(range(256)) + "Привет".encode()
    name = "Смета №1.txt"
    first = client.post(
        "/api/admin/files",
        headers=headers,
        files=[
            ("files", (name, payload, "text/plain")),
            ("files", ("second.bin", b"\x00\x01\xff", "application/octet-stream")),
        ],
    )
    assert first.status_code == 200, first.text
    items = first.json()["items"]
    assert len(items) == 2
    saved = next(row for row in items if row["original_name"] == name)
    downloaded = client.get(saved["download_url"])
    assert downloaded.status_code == 200
    assert downloaded.content == payload
    disposition = downloaded.headers["content-disposition"]
    assert "attachment;" in disposition
    assert quote(name, safe="") in disposition
    assert name not in disposition
    assert "filename*=UTF-8''" in disposition

    found = client.get("/api/admin/files", params={"q": "Смета"})
    assert [row["id"] for row in found.json()["items"]] == [saved["id"]]
    assert found.json()["total_bytes"] == len(payload) + 3
    assert found.json()["quota_bytes"] == 3500 * 1024 * 1024

    removed = client.delete(f"/api/admin/files/{saved['id']}", headers=headers)
    assert removed.status_code == 200
    assert client.get(saved["download_url"]).status_code == 404
    assert client.delete(f"/api/admin/files/{items[1]['id']}", headers=headers).status_code == 200

    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    get_settings.cache_clear()
    too_big = client.post(
        "/api/admin/files",
        headers=headers,
        files={"files": ("big.bin", b"x" * (1024 * 1024 + 1), "application/octet-stream")},
    )
    assert too_big.status_code == 413
    assert "больше допустимого" in too_big.json()["detail"]
    assert client.get("/api/admin/files").json()["total_bytes"] == 0

    monkeypatch.setenv("MAX_UPLOAD_MB", "50")
    monkeypatch.setenv("MAX_TOTAL_STORAGE_MB", "1")
    get_settings.cache_clear()
    chunk = b"q" * (600 * 1024)
    accepted = client.post(
        "/api/admin/files",
        headers=headers,
        files={"files": ("one.bin", chunk, "application/octet-stream")},
    )
    assert accepted.status_code == 200, accepted.text
    overflow = client.post(
        "/api/admin/files",
        headers=headers,
        files=[
            ("files", ("two.bin", chunk, "application/octet-stream")),
            ("files", ("three.bin", chunk, "application/octet-stream")),
        ],
    )
    assert overflow.status_code == 413
    assert overflow.json()["code"] == "storage_quota"
    assert "Не хватает места" in overflow.json()["detail"]
    left = client.get("/api/admin/files").json()
    assert left["total_bytes"] == len(chunk)
    assert [row["original_name"] for row in left["items"]] == ["one.bin"]

    spec = client.get("/openapi.json").json()
    paths = spec["paths"]
    for path in (
        "/api/admin/files",
        "/api/admin/files/{file_id}/download",
        "/api/admin/files/{file_id}",
    ):
        assert path in paths
    assert "post" in paths["/api/admin/files"]
    assert "AdminFilesUpload" in spec["components"]["schemas"]
