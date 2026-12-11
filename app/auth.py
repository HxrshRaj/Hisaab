"""Password login with a signed session cookie."""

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


def check_password(password: str, hashed: str) -> bool:
    raw = password.encode()
    return len(raw) <= MAX_PASSWORD_BYTES and bcrypt.checkpw(raw, hashed.encode())


def authenticate(db: Session, email: str, password: str) -> User | None:
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    matches = check_password(password, user.password_hash if user else _DUMMY_HASH)
    return user if user and matches else None


def optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    user_id = request.session.get("user_id")
    return db.get(User, user_id) if user_id else None


def current_user(request: Request, user: User | None = Depends(optional_user)) -> User:
    if user is None:
        raise LoginRequired(request)
    return user


def safe_next(path: str) -> str:
    """Only redirect within this site."""
    if path.startswith("/") and not path.startswith("//") and "\\" not in path:
        return path
    return "/dashboard"
