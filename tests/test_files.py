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
        "files-breadcrumbs",
        "breadcrumb-item",
        "folder-create",
        "folder-name-input",
        "folder-create-submit",
        "move-dialog",
        "move-target",
        "move-submit",
        "select-all",
        "bulk-bar",
        "bulk-move",
        "bulk-download",
        "bulk-delete",
        "view-toggle",
        "files-upload-folder",
        "sort-select",
        "sidebar",
        "folder-tree",
        "tree-item",
        "create-menu",
        "upload-panel",
        "drop-overlay",
        "drop-zone",
        "context-menu",
        "empty-state",
    ):
        assert f'data-testid="{testid}"' in page.text
    assert 'data-quota="3670016000"' in page.text
    assert "3,4 ГБ" in page.text
    assert "Занято 0 Б из 3,4 ГБ" in page.text
    assert 'href="/admin/files"' in page.text
    assert "Загрузятся в «Мои файлы»" in page.text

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


def test_folders_nest_move_zip_and_reset(client, monkeypatch):
    import io
    import zipfile

    _reset(client)
    assert client.post("/api/admin/folders", json={"name": "Секрет"}).status_code == 401
    _login(client, "user1@test.local", "User12345")
    user_headers = auth_headers(client)
    assert client.post("/api/admin/folders", headers=user_headers, json={"name": "Секрет"}).status_code == 403
    client.post("/api/auth/logout", headers=user_headers)

    _login(client)
    headers = auth_headers(client)
    created = client.post("/api/admin/folders", headers=headers, json={"name": "Документы"})
    assert created.status_code == 200, created.text
    root_id = created.json()["folder"]["id"]
    nested = client.post("/api/admin/folders", headers=headers, json={"name": "Вложенная", "parent_id": root_id})
    assert nested.status_code == 200, nested.text
    nested_id = nested.json()["folder"]["id"]
    deep = client.post("/api/admin/folders", headers=headers, json={"name": "Глубже", "parent_id": nested_id})
    assert deep.status_code == 200
    duplicate = client.post("/api/admin/folders", headers=headers, json={"name": "Документы"})
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "name_taken"
    invalid = client.post("/api/admin/folders", headers=headers, json={"name": "a/b"})
    assert invalid.status_code == 422
    assert client.post("/api/admin/folders", headers=headers, json={"name": ""}).status_code == 422
    assert client.post("/api/admin/folders", headers=headers, json={"name": "я" * 256}).status_code == 422

    cycle = client.patch(f"/api/admin/folders/{root_id}", headers=headers, json={"parent_id": nested_id})
    assert cycle.status_code == 400
    assert cycle.json()["code"] == "folder_cycle"
    assert client.patch(f"/api/admin/folders/{root_id}", headers=headers, json={"parent_id": root_id}).status_code == 400

    uploaded = client.post(
        "/api/admin/files",
        headers=headers,
        data={"folder_id": str(root_id), "paths": "заметка.txt"},
        files={"files": ("заметка.txt", b"hello", "text/plain")},
    )
    assert uploaded.status_code == 200, uploaded.text
    file_id = uploaded.json()["items"][0]["id"]
    again = client.post(
        "/api/admin/files",
        headers=headers,
        data={"folder_id": str(root_id)},
        files={"files": ("заметка.txt", b"no", "text/plain")},
    )
    assert again.status_code == 409

    other = client.post(
        "/api/admin/files",
        headers=headers,
        files={"files": ("заметка.txt", b"root", "text/plain")},
    )
    assert other.status_code == 200, other.text
    other_id = other.json()["items"][0]["id"]
    conflict = client.patch(f"/api/admin/files/{other_id}", headers=headers, json={"folder_id": root_id})
    assert conflict.status_code == 409

    moved = client.patch(f"/api/admin/files/{other_id}", headers=headers, json={"name": "другая.txt", "folder_id": nested_id})
    assert moved.status_code == 200, moved.text
    children = client.get(f"/api/admin/folders/{nested_id}/children").json()
    assert [row["original_name"] for row in children["files"]] == ["другая.txt"]
    root_children = client.get("/api/admin/folders/root/children?sort=name").json()
    assert [row["name"] for row in root_children["folders"]] == ["Документы"]
    assert any(row["id"] == file_id for row in client.get(f"/api/admin/folders/{root_id}/children").json()["files"])
    assert root_children["breadcrumbs"][0]["name"] == "Мои файлы"

    extra = client.post("/api/admin/files", headers=headers, files={"files": ("ещё.txt", b"more", "text/plain")})
    extra_id = extra.json()["items"][0]["id"]
    bulk = client.post(
        "/api/admin/items/move",
        headers=headers,
        json={"file_ids": [extra_id], "folder_ids": [deep.json()["folder"]["id"]], "folder_id": nested_id},
    )
    assert bulk.status_code == 200, bulk.text
    after_bulk = client.get(f"/api/admin/folders/{nested_id}/children").json()
    assert {row["original_name"] for row in after_bulk["files"]} == {"другая.txt", "ещё.txt"}
    assert any(row["name"] == "Глубже" for row in after_bulk["folders"])

    page = client.get(f"/admin/files/f/{root_id}")
    assert page.status_code == 200
    for testid in ("folder-item", "folder-name", "folder-open", "item-menu", "item-rename", "item-move", "item-delete", "item-checkbox", "file-item"):
        assert f'data-testid="{testid}"' in page.text
    assert 'data-testid="file-name"' in page.text
    assert 'data-testid="drop-zone"' in page.text
    assert "Загрузятся в «Документы»" in page.text

    archive = client.get(f"/api/admin/folders/{root_id}/download")
    assert archive.status_code == 200
    assert archive.headers["content-type"].startswith("application/zip")
    packed = zipfile.ZipFile(io.BytesIO(archive.content))
    assert "Документы/заметка.txt" in packed.namelist()
    assert packed.read("Документы/заметка.txt") == b"hello"
    assert "Документы/Вложенная/другая.txt" in packed.namelist()

    tree = client.post(
        "/api/admin/files",
        headers=headers,
        data={"paths": "альбом/лето/фото.txt"},
        files={"files": ("фото.txt", "снимок".encode(), "text/plain")},
    )
    assert tree.status_code == 200, tree.text
    album = client.get("/api/admin/folders/root/children").json()
    album_id = next(row["id"] for row in album["folders"] if row["name"] == "альбом")
    summer = client.get(f"/api/admin/folders/{album_id}/children").json()
    summer_id = next(row["id"] for row in summer["folders"] if row["name"] == "лето")
    photo = client.get(f"/api/admin/folders/{summer_id}/children").json()["files"][0]
    assert photo["original_name"] == "фото.txt"
    assert client.get(photo["download_url"]).content == "снимок".encode()

    used = client.get("/api/admin/files").json()["total_bytes"]
    removed = client.delete(f"/api/admin/folders/{album_id}", headers=headers)
    assert removed.status_code == 200, removed.text
    assert removed.json()["deleted_files"] >= 1
    assert client.get("/api/admin/files").json()["total_bytes"] == used - len("снимок".encode())
    assert client.get(f"/api/admin/folders/{album_id}/children").status_code == 404

    kept_folder = root_id
    kept_file = file_id
    _reset(client)
    _login(client)
    survived = client.get("/api/admin/folders/root/children").json()
    assert any(row["id"] == kept_folder for row in survived["folders"])
    assert client.get(f"/api/admin/files/{kept_file}/download").content == b"hello"
