"""The FastAPI application: web pages at /, MCP tools at /mcp/<token>."""

import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware

from app import mcp_server, web
from app.auth import LoginRequired
from app.config import IS_PRODUCTION, SECRET_KEY, SEED_DEMO
from app.db import Base, SessionLocal, engine
from app.seed import seed_demo


class HideTokens(logging.Filter):
    """The connector token is part of the MCP URL, so keep it out of the access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                re.sub(r"/mcp/[^\s?\"]+", "/mcp/[hidden]", arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        return True


logging.getLogger("uvicorn.access").addFilter(HideTokens())


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    if SEED_DEMO:
        with SessionLocal() as db:
            seed_demo(db)
    async with mcp_server.endpoint.start():
        yield


app = FastAPI(title="Hisaab", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'; object-src 'none'"
    ),
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}


@app.middleware("http")
async def protect(request: Request, call_next):
    """Reject forms posted from other sites, and add security headers."""
    if request.method == "POST" and not request.url.path.startswith("/mcp"):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return PlainTextResponse("Cross-site request refused", 403)
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    session_cookie="hisaab_session",
    same_site="lax",
    https_only=IS_PRODUCTION,
    max_age=14 * 24 * 3600,
)


@app.exception_handler(LoginRequired)
async def go_to_login(request: Request, error: LoginRequired):
    return RedirectResponse(error.url, 303)


@app.exception_handler(HTTPException)
async def error_page(request: Request, error: HTTPException):
    return web.render(request, "error.html", {"code": error.status_code}, error.status_code)


@app.exception_handler(RequestValidationError)
async def bad_address(request: Request, error: RequestValidationError):
    return web.render(request, "error.html", {"code": 404}, 404)


@app.get("/healthz")
def healthz():
    # Deliberately skips the database: Render polls this, and waking Neon every
    # few seconds would use up its free compute hours.
    return {"status": "ok", "database": engine.dialect.name}


app.include_router(web.router)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.mount("/mcp", mcp_server.endpoint)
