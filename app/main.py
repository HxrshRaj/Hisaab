"""The FastAPI application: web pages at /, MCP tools at /mcp/<token>."""

import hmac
import logging
import re
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import anyio.to_thread
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware
from starlette.routing import Route

from app import accounts, api, audit, logs, mcp_server, migrate, oauth, reminders, web
from app.auth import CsrfFailed, LoginRequired
from app.config import (
    CRON_SECRET,
    IS_PRODUCTION,
    LOG_FORMAT,
    MIGRATE_ON_START,
    PUSH_ENABLED,
    SECRET_KEY,
    SEED_DEMO,
)
from app.db import Base, SessionLocal, engine
from app.ratelimit import limiter
from app.seed import seed_demo

logs.configure(LOG_FORMAT)
access_log = logging.getLogger("hisaab.access")


def hide_secrets(text: str) -> str:
    """Remove what would let a log reader act as someone else: connector tokens and invoice links in
    the path, and everything in the query string (sign-in tokens, OAuth codes)."""
    text = re.sub(r"/mcp/[^\s?\"]+", "/mcp/[hidden]", text)
    text = re.sub(r"/i/[^\s?/\"]+", "/i/[hidden]", text)
    return re.sub(r"\?[^\s\"]+", "?[hidden]", text)


class HideTokens(logging.Filter):
    """uvicorn logs the full URL, so clean it first."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(hide_secrets(arg) if isinstance(arg, str) else arg for arg in record.args)
        return True


logging.getLogger("uvicorn.access").addFilter(HideTokens())


@asynccontextmanager
async def lifespan(app: FastAPI):
    if MIGRATE_ON_START:
        migrate.upgrade_on_start(engine)
    else:
        Base.metadata.create_all(engine)
    if SEED_DEMO:
        with SessionLocal() as db:
            seed_demo(db)
    async with mcp_server.endpoint.start():
        yield


app = FastAPI(title="Hisaab", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

SECURITY_HEADERS = {
    "Content-Security-Policy": web.csp(),
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    # The app loads only its own resources (self, data: images), so isolate it from other
    # origins: a cross-site page can neither embed our responses nor share a browsing group.
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Embedder-Policy": "require-corp",
}
if IS_PRODUCTION:
    SECURITY_HEADERS["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

# Called by machines (MCP and OAuth clients, the scheduler), not by forms, so no Origin check.
OAUTH_PATHS = ("/register", "/authorize", "/token", "/revoke")
NO_ORIGIN_CHECK = ("/api/", "/mcp", "/token", "/register", "/revoke", "/authorize", "/tasks/")


@app.middleware("http")
async def protect(request: Request, call_next):
    """Reject forms posted from other sites, add security headers, and log each request."""
    request_id = request.headers.get("x-request-id", "")[:64] or secrets.token_hex(8)
    logs.request_id.set(request_id)
    started = time.perf_counter()
    if request.method == "POST" and not request.url.path.startswith(NO_ORIGIN_CHECK):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return PlainTextResponse("Cross-site request refused", 403)
    wait = limiter.check("oauth", audit.client_ip(request)) if request.url.path in OAUTH_PATHS else None
    if wait is not None:
        response = JSONResponse({"error": "temporarily_unavailable"}, 429, headers={"Retry-After": str(wait)})
    else:
        response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    response.headers["X-Request-ID"] = request_id
    path = hide_secrets(request.url.path)
    access_log.info(
        "%s %s %s",
        request.method,
        path,
        response.status_code,
        extra={
            "method": request.method,
            "path": path,
            "status": response.status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        },
    )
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


@app.exception_handler(CsrfFailed)
async def csrf_failed(request: Request, error: CsrfFailed):
    message = "This form expired or came from somewhere else. Go back, reload the page and try again."
    return web.render(request, "error.html", {"code": 403, "message": message}, 403)


@app.exception_handler(HTTPException)
async def error_page(request: Request, error: HTTPException):
    if request.url.path.startswith("/api/"):
        return api.error_response(error.status_code, error.detail, error.headers)
    response = web.render(request, "error.html", {"code": error.status_code}, error.status_code)
    if error.headers:
        response.headers.update(error.headers)
    return response


@app.exception_handler(RequestValidationError)
async def bad_address(request: Request, error: RequestValidationError):
    if request.url.path.startswith("/api/"):
        return api.validation_response(error)
    return web.render(request, "error.html", {"code": 404}, 404)


@app.get("/healthz")
def healthz():
    """Liveness. Deliberately skips the database: Render polls this, and waking Neon every
    few seconds would use up its free compute hours."""
    return {"status": "ok", "database": engine.dialect.name}


def _readiness() -> dict:
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    current, head = migrate.current_revision(engine), migrate.head_revision()
    return {"database": "ok", "migration": current, "migration_head": head, "migrated": current == head}


@app.get("/readyz")
async def readyz():
    """Readiness: the database answers and the schema is at the newest migration."""
    try:
        state = await anyio.to_thread.run_sync(_readiness)
    except Exception as error:  # noqa: BLE001 - report any failure as not ready
        logging.getLogger("hisaab").warning("Not ready: %s", type(error).__name__)
        return JSONResponse({"status": "unavailable", "database": "unreachable"}, 503)
    ready = state["migrated"] or not MIGRATE_ON_START
    return JSONResponse({"status": "ok" if ready else "migrating", **state}, 200 if ready else 503)


@app.post("/tasks/daily")
async def daily_job(request: Request):
    """Issue due recurring invoices and send reminders. Called once a day by a scheduler."""
    sent = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not CRON_SECRET or not hmac.compare_digest(sent, CRON_SECRET):
        return JSONResponse({"error": "unauthorized"}, 401)

    def work():
        with SessionLocal() as db:
            return reminders.run_daily(db)

    result = await anyio.to_thread.run_sync(work)
    counts = {"invoices_issued": result.invoices_issued, "reminders_sent": result.reminders_sent}
    if PUSH_ENABLED:
        counts["pushes_sent"] = result.pushes_sent
    return counts


for route in oauth.routes():
    app.router.routes.append(route)
app.include_router(api.router)
app.include_router(accounts.router)
app.include_router(web.router)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
# /mcp takes OAuth bearer tokens; /mcp/<connector-token> is the older secret-link form.
app.router.routes.append(Route("/mcp", mcp_server.endpoint, methods=["GET", "POST", "DELETE"]))
app.mount("/mcp", mcp_server.endpoint)
