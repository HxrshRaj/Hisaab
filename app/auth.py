"""Password login with a signed session cookie."""

import hmac
import secrets
from urllib.parse import quote

import bcrypt
from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User

MAX_PASSWORD_BYTES = 72  # bcrypt's own limit


class LoginRequired(Exception):
    def __init__(self, request: Request):
        self.url = "/login"
        if request.method == "GET":
            self.url += "?next=" + quote(request.url.path, safe="/")


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


# Checked when the email is unknown, so both cases take the same time.
_DUMMY_HASH = hash_password("no such user")


def has_password(user: User) -> bool:
    return bool(user.password_hash)


def check_password(password: str, hashed: str) -> bool:
    """Accounts made with an email link or GitHub have no password (an empty hash) and never match."""
    raw = password.encode()
    if not hashed or not password or len(raw) > MAX_PASSWORD_BYTES:
        bcrypt.checkpw(b"timing", _DUMMY_HASH.encode())  # same cost either way
        return False
    return bcrypt.checkpw(raw, hashed.encode())


def authenticate(db: Session, email: str, password: str) -> User | None:
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    matches = check_password(password, user.password_hash if user else _DUMMY_HASH)
    return user if user and matches else None


class CsrfFailed(Exception):
    pass


def csrf_token(request: Request) -> str:
    """The session's anti-forgery token, made on first use."""
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


async def verify_csrf(request: Request) -> None:
    """Every form post must echo the session's token (synchronizer-token pattern).

    FastAPI caches the parsed form on the request, so reading it here costs nothing extra.
    """
    if request.method != "POST":
        return
    sent = request.headers.get("x-csrf-token")
    if sent is None:
        form = await request.form()
        value = form.get("csrf_token")
        sent = value if isinstance(value, str) else None
    expected = request.session.get("csrf")
    if not expected or not sent or not hmac.compare_digest(sent, expected):
        raise CsrfFailed()


def optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    user_id = request.session.get("user_id")
    user = db.get(User, user_id) if user_id else None
    # The cookie is signed but lives in the browser, so clearing it does not cancel a stolen copy.
    # "Sign out everywhere" raises the user's epoch, which does. Older cookies have no epoch: 0.
    if user is None or request.session.get("epoch", 0) != user.session_epoch:
        return None
    return user


def current_user(request: Request, user: User | None = Depends(optional_user)) -> User:
    if user is None:
        raise LoginRequired(request)
    return user


def safe_next(path: str) -> str:
    """Only redirect within this site."""
    if path.startswith("/") and not path.startswith("//") and "\\" not in path:
        return path
    return "/dashboard"
