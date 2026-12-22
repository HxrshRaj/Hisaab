"""Signing up and signing in: email links (magic links) and GitHub.

Password sign-in stays for accounts that have a password, such as the shared demo.
Both new methods create the account on first use, so there is no separate sign-up form.
"""

import logging
import secrets
from datetime import timedelta
from typing import Annotated
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, mail, services
from app.auth import optional_user, safe_next, verify_csrf
from app.clock import utcnow
from app.config import (
    DEMO_EMAIL,
    GITHUB_CLIENT_ID,
    GITHUB_CLIENT_SECRET,
    GITHUB_LOGIN_ENABLED,
    PUBLIC_BASE_URL,
)
from app.db import get_db
from app.models import MagicLink, User
from app.ratelimit import limiter
from app.validation import EMAIL_RE
from app.web import go, render

logger = logging.getLogger("hisaab.accounts")
router = APIRouter(dependencies=[Depends(verify_csrf)])
Db = Annotated[Session, Depends(get_db)]
MAGIC_TTL = timedelta(minutes=15)


def too_many(bucket: str, request: Request, extra: str = "") -> None:
    wait = limiter.check(bucket, audit.client_ip(request) + extra)
    if wait is not None:
        raise HTTPException(429, headers={"Retry-After": str(wait)})


def start_session(request: Request, db: Session, user: User, method: str) -> None:
    """Log the person in. The old session is dropped first, so a planted session id is useless."""
    request.session.clear()
    request.session["user_id"] = user.id
    request.session["epoch"] = user.session_epoch
    audit.record(db, "login", user.id, request, method)
    db.commit()


def find_or_create(
    db: Session, email: str, *, github_id: str | None = None, name: str = ""
) -> tuple[User, bool]:
    email = email.strip().lower()
    user = db.scalar(select(User).where(User.github_id == github_id)) if github_id else None
    user = user or db.scalar(select(User).where(User.email == email))
    created = user is None
    if created:
        user = User(
            name=(name or email.split("@")[0])[:120],
            email=email,
            password_hash="",
            business_name="",
            connector_token=services.new_token(),
        )
        db.add(user)
    user.email_verified = True
    if github_id and user.github_id is None:
        user.github_id = github_id
    db.flush()
    if created:
        audit.record(db, "signup", user.id, None, "github" if github_id else "email link")
    db.commit()
    return user, created


def after_login(user: User, created: bool, next_path: str = "/dashboard") -> str:
    return "/welcome" if created or not user.business_name else safe_next(next_path)


# --- Email links -------------------------------------------------------------


def create_magic_link(db: Session, email: str) -> str:
    token = secrets.token_urlsafe(32)
    db.add(MagicLink(token_hash=services.hash_secret(token), email=email, expires_at=utcnow() + MAGIC_TTL))
    db.commit()
    return f"{PUBLIC_BASE_URL}/login/link?token={token}"


@router.post("/login/email")
def send_magic_link(request: Request, db: Db, email: Annotated[str, Form()] = ""):
    email = email.strip().lower()
    context = {
        "email": email,
        "github": GITHUB_LOGIN_ENABLED,
        "email_login": mail.enabled() or mail.show_links_on_page(),
    }
    if not EMAIL_RE.fullmatch(email) or len(email) > 200:
        context["error"] = "Enter an email address like name@company.com."
        return render(request, "login.html", context, 422)
    if email == DEMO_EMAIL:
        context["error"] = "The demo account signs in with its password."
        return render(request, "login.html", context, 422)
    too_many("magic", request)
    too_many("magic", request, "|" + email)
    link = create_magic_link(db, email)
    if mail.enabled():
        mail.send(
            email,
            "Your Hisaab sign-in link",
            f"Open this link to sign in to Hisaab. It works once, for 15 minutes:\n\n{link}\n\n"
            "If you didn't ask for it, ignore this email.",
            f'<p>Open this link to sign in to Hisaab. It works once, for 15 minutes.</p><p><a href="{link}">'
            "Sign in to Hisaab</a></p><p>If you didn't ask for it, ignore this email.</p>",
        )
    audit.record(db, "magic_link_requested", None, request, email)
    db.commit()
    context["sent"] = True
    if mail.show_links_on_page():
        context["dev_link"] = link  # local development only: there is no mail provider
    return render(request, "login_sent.html", context)


@router.get("/login/link")
def confirm_magic_link(request: Request, token: str = ""):
    """Show a button instead of signing in on GET, so email scanners that open links can't use them up."""
    return render(request, "login_link.html", {"token": token})


@router.post("/login/link")
def use_magic_link(request: Request, db: Db, token: Annotated[str, Form()] = ""):
    too_many("login", request)
    row = db.get(MagicLink, services.hash_secret(token)) if token else None
    if row is None or row.used_at is not None or row.expires_at < utcnow():
        audit.record(db, "magic_link_rejected", None, request)
        db.commit()
        context = {"error": "That sign-in link has expired or was already used. Ask for a new one."}
        return render(request, "login_link.html", context, 400)
    row.used_at = utcnow()
    user, created = find_or_create(db, row.email)
    start_session(request, db, user, "email link")
    return go(after_login(user, created))


# --- GitHub --------------------------------------------------------------------


GITHUB_AUTHORIZE = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN = "https://github.com/login/oauth/access_token"
GITHUB_API = "https://api.github.com"


def github_profile(code: str) -> dict:
    """Exchange the code and return {'id', 'login', 'name', 'email'} with a verified primary email."""
    with httpx.Client(timeout=15, headers={"Accept": "application/json"}) as http:
        token = http.post(
            GITHUB_TOKEN,
            data={"client_id": GITHUB_CLIENT_ID, "client_secret": GITHUB_CLIENT_SECRET, "code": code},
        ).json()
        access = token.get("access_token")
        if not access:
            raise ValueError(token.get("error", "no access token"))
        headers = {"Authorization": f"Bearer {access}", "X-GitHub-Api-Version": "2022-11-28"}
        profile = http.get(f"{GITHUB_API}/user", headers=headers).json()
        emails = http.get(f"{GITHUB_API}/user/emails", headers=headers).json()
    verified = [e for e in emails if isinstance(e, dict) and e.get("verified")]
    primary = next((e["email"] for e in verified if e.get("primary")), None)
    return {
        "id": str(profile["id"]),
        "login": profile.get("login", ""),
        "name": profile.get("name") or profile.get("login", ""),
        "email": primary or (verified[0]["email"] if verified else None),
    }


@router.get("/auth/github")
def github_start(request: Request, next: str = "/dashboard"):
    if not GITHUB_LOGIN_ENABLED:
        raise HTTPException(404)
    too_many("login", request)
    state = secrets.token_urlsafe(24)
    request.session["github_state"] = state
    request.session["github_next"] = safe_next(next)
    query = urlencode(
        {
            "client_id": GITHUB_CLIENT_ID,
            "redirect_uri": f"{PUBLIC_BASE_URL}/auth/github/callback",
            "scope": "read:user user:email",
            "state": state,
            "allow_signup": "true",
        }
    )
    return go(f"{GITHUB_AUTHORIZE}?{query}")


@router.get("/auth/github/callback")
def github_callback(request: Request, db: Db, code: str = "", state: str = "", error: str = ""):
    expected = request.session.pop("github_state", None)
    next_path = request.session.pop("github_next", "/dashboard")
    if not GITHUB_LOGIN_ENABLED:
        raise HTTPException(404)
    if error or not code or not expected or not secrets.compare_digest(state, expected):
        audit.record(db, "github_login_rejected", None, request, error or "state mismatch")
        db.commit()
        return render(
            request, "login.html", {"error": "GitHub sign-in was cancelled or expired. Try again."}, 400
        )
    try:
        profile = github_profile(code)
    except (httpx.HTTPError, ValueError, KeyError) as problem:
        logger.warning("GitHub sign-in failed: %s", type(problem).__name__)
        return render(request, "login.html", {"error": "GitHub sign-in failed. Try again."}, 502)
    if not profile["email"]:
        message = "Your GitHub account has no verified email address, which Hisaab needs."
        return render(request, "login.html", {"error": message}, 400)
    user, created = find_or_create(db, profile["email"], github_id=profile["id"], name=profile["name"])
    start_session(request, db, user, "github")
    return go(after_login(user, created, next_path))


# --- First run -------------------------------------------------------------------


@router.get("/welcome")
def welcome(request: Request, user: Annotated[User | None, Depends(optional_user)]):
    if user is None:
        return go("/login")
    return render(request, "welcome.html", {"user": user, "fields": {"business_name": user.business_name}})
