"""Ширина панели файлов на узком экране: поиск и сортировка не наезжают друг на друга."""

import json
import shutil
import socket
import threading
import time
import urllib.request

import pytest

from app.main import app
from tests.conftest import admin_password

playwright_sync = pytest.importorskip("playwright.sync_api")
sync_playwright = playwright_sync.sync_playwright

CHROME = shutil.which("google-chrome") or shutil.which("google-chrome-stable") or shutil.which("chromium") or shutil.which("chromium-browser")


def _intersects(left: dict, right: dict) -> bool:
    return not (
        left["right"] <= right["x"] + 0.5
        or right["right"] <= left["x"] + 0.5
        or left["bottom"] <= right["y"] + 0.5
        or right["bottom"] <= left["y"] + 0.5
    )


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture(scope="module")
def live_server():
    import uvicorn

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + "/api/health", timeout=0.3) as response:
                if response.status == 200:
                    break
        except Exception:
            time.sleep(0.1)
    else:
        pytest.fail("сервер для проверки вёрстки не поднялся")
    yield base
    server.should_exit = True
    thread.join(timeout=5)


def _boxes(page):
    return page.evaluate(
        """() => {
          const read = (selector) => {
            const node = document.querySelector(selector);
            const rect = node.getBoundingClientRect();
            return {x: rect.x, y: rect.y, w: rect.width, h: rect.height, right: rect.right, bottom: rect.bottom};
          };
          return {
            search: read("[data-testid='files-search']"),
            sort: read("[data-testid='sort-select']"),
            view: read("[data-testid='view-toggle']"),
            bar: read("[data-testid='files-toolbar']"),
          };
        }"""
    )


def test_mobile_toolbar_controls_do_not_overlap(live_server):
    if not CHROME:
        pytest.skip("нет Chrome для проверки раскладки")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page()
        page.goto(live_server + "/api/health")
        token = next(cookie["value"] for cookie in page.context.cookies() if cookie["name"] == "lot_csrf")
        page.request.post(live_server + "/api/testing/reset")
        login = page.request.post(
            live_server + "/api/auth/login",
            headers={"X-CSRF-Token": token, "Content-Type": "application/json"},
            data=json.dumps({"email": "admin@test.local", "password": admin_password()}),
        )
        assert login.ok, login.text()
        page.goto(live_server + "/admin/files")
        assert page.locator("[data-testid='files-search']").is_visible()
        for width in (320, 360, 390):
            page.set_viewport_size({"width": width, "height": 844})
            boxes = _boxes(page)
            assert not _intersects(boxes["search"], boxes["sort"]), (width, boxes)
            assert not _intersects(boxes["search"], boxes["view"]), (width, boxes)
            assert not _intersects(boxes["sort"], boxes["view"]), (width, boxes)
            assert boxes["search"]["bottom"] <= boxes["sort"]["y"] + 1, (width, boxes)
            assert boxes["search"]["w"] >= boxes["bar"]["w"] - 4, (width, boxes)
            assert boxes["sort"]["w"] >= 72, (width, boxes)
        page.set_viewport_size({"width": 1280, "height": 800})
        desktop = _boxes(page)
        assert not _intersects(desktop["search"], desktop["sort"]), desktop
        assert abs(desktop["search"]["y"] - desktop["sort"]["y"]) < 8, desktop
        browser.close()


def test_folder_navigation_keeps_the_page_and_history(live_server):
    if not CHROME:
        pytest.skip("нет Chrome для проверки раскладки")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page()
        page.goto(live_server + "/api/health")
        token = next(cookie["value"] for cookie in page.context.cookies() if cookie["name"] == "lot_csrf")
        page.request.post(live_server + "/api/testing/reset")
        login = page.request.post(
            live_server + "/api/auth/login",
            headers={"X-CSRF-Token": token, "Content-Type": "application/json"},
            data=json.dumps({"email": "admin@test.local", "password": admin_password()}),
        )
        assert login.ok, login.text()
        token = next(cookie["value"] for cookie in page.context.cookies() if cookie["name"] == "lot_csrf")
        created = page.request.post(
            live_server + "/api/admin/folders",
            headers={"X-CSRF-Token": token, "Content-Type": "application/json"},
            data=json.dumps({"name": "Чертежи"}),
        )
        assert created.ok, created.text()
        page.goto(live_server + "/admin/files")
        page.evaluate(
            """() => {
              window.__keep = 1;
              const panel = document.querySelector("[data-testid='upload-panel']");
              panel.hidden = false;
              const row = document.createElement("div");
              row.id = "keep-upload";
              row.textContent = "big.bin";
              document.querySelector("[data-testid='files-upload-progress']").append(row);
              window.__panel = panel;
            }"""
        )
        page.locator("[data-testid='folder-tree'] a[href*='/admin/files/f/']").click()
        page.wait_for_url("**/admin/files/f/**")
        assert page.evaluate(
            """() => window.__keep === 1
              && document.getElementById("keep-upload") !== null
              && document.querySelector("[data-testid='upload-panel']") === window.__panel"""
        )
        assert "Чертежи" in page.locator("[data-testid='drop-zone']").inner_text()
        assert "Один файл до 1 ГБ" in page.locator("[data-testid='drop-zone']").inner_text()
        page.go_back()
        page.wait_for_function("() => location.pathname === '/admin/files'")
        assert page.evaluate("() => window.__keep === 1 && document.getElementById('keep-upload') !== null")
        assert "Мои файлы" in page.locator("[data-testid='drop-zone']").inner_text()
        page.go_forward()
        page.wait_for_url("**/admin/files/f/**")
        assert page.evaluate("() => window.__keep === 1")
        assert "Чертежи" in page.locator("[data-testid='drop-zone']").inner_text()
        browser.close()
