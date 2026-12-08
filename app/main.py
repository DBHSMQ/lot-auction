import logging
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import get_settings
from app.database import get_sessionmaker
from app.deps import load_user
from app.errors import BusinessError
from app.routers.api import router as api_router
from app.routers.files_pages import router as files_pages_router
from app.routers.listings_pages import router as listing_pages_router
from app.routers.messages_pages import router as messages_pages_router
from app.routers.pages import render, router as pages_router
from app.security import new_token
from app.services.images import resolve_media, upload_root
from app.texts import NOT_FOUND, SERVER_ERROR, VALIDATION
from app.web import CSRF_COOKIE, FLASH_COOKIE, SESSION_COOKIE, json_error, read_flash, redirect

logger = logging.getLogger("lot")
ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    upload_root()
    yield


def _install_openapi(app: FastAPI) -> None:
    def custom():
        if app.openapi_schema:
            return app.openapi_schema
        from fastapi.openapi.utils import get_openapi

        schema = get_openapi(
            title=app.title,
            version=app.version,
            summary=app.summary,
            description=app.description,
            routes=app.routes,
        )
        components = schema.setdefault("components", {}).setdefault("schemas", {})
        components["ListingWrite"] = {
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": 3, "maxLength": 100},
                "description": {"type": "string", "minLength": 10, "maxLength": 2000},
                "price": {"type": "integer", "minimum": 1, "maximum": 10000000},
                "category_id": {"type": "integer"},
                "city": {"type": "string"},
                "condition": {"type": "string", "enum": ["new", "used"]},
            },
            "required": ["title", "description", "price", "category_id", "city", "condition"],
        }
        components["ListingStatusWrite"] = {
            "type": "object",
            "properties": {"status": {"type": "string", "enum": ["active", "sold", "archived"]}},
            "required": ["status"],
        }
        components["MessageWrite"] = {
            "type": "object",
            "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 2000}},
            "required": ["text"],
        }
        components["ConversationOpen"] = {
            "type": "object",
            "properties": {
                "listing_id": {"type": "integer"},
                "lot_id": {"type": "integer"},
            },
        }
        components["ProfileWrite"] = {
            "type": "object",
            "properties": {
                "display_name": {"type": "string", "minLength": 2, "maxLength": 50},
                "phone": {
                    "type": "string",
                    "nullable": True,
                    "description": "Необязательный российский номер. Пустая строка очищает поле. «8 (999) 123-45-67» сохранится как +79991234567.",
                },
                "email": {
                    "type": "string",
                    "description": "Email для входа. Меняется только если адрес ещё не занят.",
                },
                "contact_email": {
                    "type": "string",
                    "nullable": True,
                    "description": "Необязательный публичный email, это не логин. Пустая строка очищает. Если пусто, на странице продавца показывается email для входа.",
                },
                "current_password": {"type": "string"},
                "new_password": {"type": "string"},
            },
        }
        components["AdminFilesUpload"] = {
            "type": "object",
            "required": ["files"],
            "properties": {
                "files": {
                    "type": "array",
                    "items": {"type": "string", "format": "binary"},
                    "description": "Один или несколько файлов любого типа. Размер одного файла — MAX_UPLOAD_MB, сумма всех файлов — не больше MAX_TOTAL_STORAGE_MB.",
                },
                "folder_id": {
                    "type": "integer",
                    "nullable": True,
                    "description": "Папка назначения. Пусто — корень «Мои файлы».",
                },
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Относительные пути в том же порядке, что и files. Так загружается папка с вложенностью. Конфликт имени — 409.",
                },
            },
        }
        components["FolderWrite"] = {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {"type": "string", "maxLength": 255},
                "parent_id": {"type": "integer", "nullable": True, "description": "null — корень"},
            },
        }
        components["FolderPatch"] = {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "parent_id": {"type": "integer", "nullable": True},
            },
        }
        components["FilePatch"] = {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "folder_id": {"type": "integer", "nullable": True},
            },
        }
        components["ItemsMove"] = {
            "type": "object",
            "required": ["folder_id"],
            "properties": {
                "file_ids": {"type": "array", "items": {"type": "integer"}},
                "folder_ids": {"type": "array", "items": {"type": "integer"}},
                "folder_id": {"type": "integer", "nullable": True, "description": "null — корень. Папку нельзя положить в саму себя."},
            },
        }
        components["AvatarUpload"] = {
            "type": "object",
            "required": ["avatar"],
            "properties": {
                "avatar": {
                    "type": "string",
                    "format": "binary",
                    "description": "JPEG, PNG или WebP, не больше 5 МБ. Сервер обрежет фото в квадрат 256×256 и сохранит байты в Postgres.",
                },
            },
        }
        listing_body = {
            "required": True,
            "content": {
                "application/json": {"schema": {"$ref": "#/components/schemas/ListingWrite"}},
                "multipart/form-data": {
                    "schema": {
                        "allOf": [
                            {"$ref": "#/components/schemas/ListingWrite"},
                            {
                                "type": "object",
                                "properties": {
                                    "photos": {"type": "array", "items": {"type": "string", "format": "binary"}},
                                },
                            },
                        ]
                    }
                },
            },
        }
        paths = schema.get("paths", {})
        post = paths.get("/api/listings", {}).get("post")
        if post is not None:
            post["requestBody"] = listing_body
        patch = paths.get("/api/listings/{listing_id}", {}).get("patch")
        if patch is not None:
            patch["requestBody"] = listing_body
        send_path = paths.get("/api/conversations/{conversation_id}/messages", {}).get("post")
        if send_path is not None:
            send_path["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/MessageWrite"}}},
            }
        open_path = paths.get("/api/conversations", {}).get("post")
        if open_path is not None:
            open_path["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ConversationOpen"}}},
            }
        status_path = paths.get("/api/admin/listings/{listing_id}/status", {}).get("post")
        if status_path is not None:
            status_path["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ListingStatusWrite"}}},
            }
        profile_body = {
            "required": True,
            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ProfileWrite"}}},
        }
        for profile_path in ("/api/me", "/api/users/me"):
            profile_patch = paths.get(profile_path, {}).get("patch")
            if profile_patch is not None:
                profile_patch["requestBody"] = profile_body
        files_post = paths.get("/api/admin/files", {}).get("post")
        if files_post is not None:
            files_post["requestBody"] = {
                "required": True,
                "content": {"multipart/form-data": {"schema": {"$ref": "#/components/schemas/AdminFilesUpload"}}},
            }
        folder_post = paths.get("/api/admin/folders", {}).get("post")
        if folder_post is not None:
            folder_post["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/FolderWrite"}}},
            }
        folder_patch = paths.get("/api/admin/folders/{folder_id}", {}).get("patch")
        if folder_patch is not None:
            folder_patch["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/FolderPatch"}}},
            }
        file_patch = paths.get("/api/admin/files/{file_id}", {}).get("patch")
        if file_patch is not None:
            file_patch["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/FilePatch"}}},
            }
        move_post = paths.get("/api/admin/items/move", {}).get("post")
        if move_post is not None:
            move_post["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ItemsMove"}}},
            }
        avatar_post = paths.get("/api/me/avatar", {}).get("post")
        if avatar_post is not None:
            avatar_post["requestBody"] = {
                "required": True,
                "content": {"multipart/form-data": {"schema": {"$ref": "#/components/schemas/AvatarUpload"}}},
            }
        app.openapi_schema = schema
        return schema

    app.openapi = custom


def create_app() -> FastAPI:
    app = FastAPI(
        title="Лот",
        summary="Объявления и учебный аукцион",
        version="1.1.0",
        lifespan=lifespan,
    )
    app.include_router(api_router)
    app.include_router(pages_router)
    app.include_router(listing_pages_router)
    app.include_router(messages_pages_router)
    app.include_router(files_pages_router)
    _install_openapi(app)
    app.mount("/static", StaticFiles(directory=str(ROOT / "static")), name="static")

    @app.middleware("http")
    async def context_middleware(request: Request, call_next):
        token = request.cookies.get(CSRF_COOKIE)
        request.state.csrf_fresh = not bool(token)
        request.state.csrf_token = token or new_token()
        request.state.flash = read_flash(request.cookies.get(FLASH_COOKIE))
        request.state.drop_session = False
        request.state.keep_flash = False
        response = await call_next(request)
        if request.state.csrf_fresh:
            response.set_cookie(
                CSRF_COOKIE,
                request.state.csrf_token,
                max_age=7 * 24 * 3600,
                path="/",
                samesite="lax",
            )
        if getattr(request.state, "drop_session", False):
            response.delete_cookie(SESSION_COOKIE, path="/")
        if request.cookies.get(FLASH_COOKIE) and not getattr(request.state, "keep_flash", False):
            response.delete_cookie(FLASH_COOKIE, path="/")
        return response

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(ROOT / "static" / "favicon.ico")

    @app.get("/media/{name}", include_in_schema=False)
    def media(name: str):
        path = resolve_media(name)
        if path is None:
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        return FileResponse(path)

    def viewer(request: Request):
        try:
            db = get_sessionmaker()()
        except Exception:
            return None
        try:
            return load_user(request, db)
        except Exception:
            logger.exception("Не удалось прочитать сессию для страницы ошибки")
            return None
        finally:
            db.close()

    @app.exception_handler(BusinessError)
    async def business_error(request: Request, exc: BusinessError):
        if request.url.path.startswith("/api"):
            return json_error(exc)
        if exc.status_code == 401:
            return redirect(request, "/login?next=" + quote(request.url.path, safe="/"))
        return render(
            request,
            "error.html",
            exc.status_code,
            page_id="error",
            user=viewer(request),
            code=exc.status_code,
            message=exc.detail,
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        detail = exc.detail if isinstance(exc.detail, str) else NOT_FOUND
        if request.url.path.startswith("/api"):
            return JSONResponse(
                {"code": "not_found" if exc.status_code == 404 else "http_error", "detail": detail, "fields": {}, "meta": {}},
                status_code=exc.status_code,
            )
        return render(
            request,
            "error.html",
            exc.status_code,
            page_id="error",
            user=viewer(request),
            code=exc.status_code,
            message=detail if exc.status_code != 404 else "Такой страницы нет",
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, _exc: RequestValidationError):
        if request.url.path.startswith("/api"):
            return JSONResponse(
                {"code": "validation_error", "detail": VALIDATION, "fields": {}, "meta": {}},
                status_code=422,
            )
        return render(
            request,
            "error.html",
            422,
            page_id="error",
            user=viewer(request),
            code=422,
            message=VALIDATION,
        )

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        logger.exception("Необработанная ошибка: %s", exc)
        if request.url.path.startswith("/api"):
            return JSONResponse(
                {"code": "server_error", "detail": SERVER_ERROR, "fields": {}, "meta": {}},
                status_code=500,
            )
        return render(
            request,
            "error.html",
            500,
            page_id="error",
            user=None,
            code=500,
            message=SERVER_ERROR,
        )

    return app


app = create_app()
