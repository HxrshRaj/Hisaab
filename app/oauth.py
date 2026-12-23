"""OAuth 2.1 for remote MCP clients, following the MCP authorization spec.

Hisaab is both the authorization server and the resource server:

- /.well-known/oauth-protected-resource/mcp  (RFC 9728) points clients at this server
- /.well-known/oauth-authorization-server     (RFC 8414) lists the endpoints below
- /register  dynamic client registration (RFC 7591), which Claude uses
- /authorize  sends the person to /oauth/consent, where they log in and approve
- /token      code exchange with PKCE S256, and refresh-token rotation
- /revoke     token revocation (RFC 7009)

The SDK's handlers do the protocol work; this module stores clients, codes and tokens in
the database. Tokens are random strings and only their SHA-256 hashes are stored.
The older /mcp/<connector-token> links keep working alongside this.
"""

import secrets
from datetime import timedelta

import anyio.to_thread
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.routes import create_auth_routes, create_protected_resource_routes
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyHttpUrl, AnyUrl
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.config import PUBLIC_BASE_URL, SECRET_KEY
from app.db import SessionLocal
from app.models import OAuthClient, OAuthCode
from app.models import OAuthToken as TokenRow
from app.services import hash_secret

SCOPE = "invoices"
READ_SCOPE = "invoices:read"  # what the person can choose to grant instead, on the consent page
RESOURCE = f"{PUBLIC_BASE_URL}/mcp"
RESOURCE_METADATA_URL = f"{PUBLIC_BASE_URL}/.well-known/oauth-protected-resource/mcp"
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=30)
CODE_TTL = timedelta(minutes=5)
REQUEST_TTL_SECONDS = 600

_requests = URLSafeTimedSerializer(SECRET_KEY, salt="hisaab-oauth-request")


def _db(work):
    def run():
        with SessionLocal() as db:
            return work(db)

    return anyio.to_thread.run_sync(run)


def _issue(db: Session, client_id: str, user_id: int, scopes: list[str], resource: str | None, grant_id: str):
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    now = utcnow()
    common = {"grant_id": grant_id, "client_id": client_id, "user_id": user_id, "resource": resource}
    db.add(
        TokenRow(
            token_hash=hash_secret(access),
            kind="access",
            scopes=" ".join(scopes),
            expires_at=now + ACCESS_TTL,
            **common,
        )
    )
    db.add(
        TokenRow(
            token_hash=hash_secret(refresh),
            kind="refresh",
            scopes=" ".join(scopes),
            expires_at=now + REFRESH_TTL,
            **common,
        )
    )
    db.commit()
    return OAuthToken(
        access_token=access,
        token_type="Bearer",
        expires_in=int(ACCESS_TTL.total_seconds()),
        refresh_token=refresh,
        scope=" ".join(scopes) or None,
    )


def revoke_grant(db: Session, grant_id: str) -> None:
    db.execute(
        update(TokenRow)
        .where(TokenRow.grant_id == grant_id, TokenRow.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


class HisaabOAuthProvider:
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        def work(db: Session):
            row = db.get(OAuthClient, client_id)
            return OAuthClientInformationFull.model_validate_json(row.info_json) if row else None

        return await _db(work)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        def work(db: Session):
            db.add(
                OAuthClient(
                    client_id=client_info.client_id,
                    client_name=(client_info.client_name or "")[:200],
                    info_json=client_info.model_dump_json(),
                )
            )
            db.commit()

        await _db(work)

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        """Send the person to Hisaab's own consent page, carrying the request in a signed value."""
        request = {
            "client_id": client.client_id,
            "redirect_uri": str(params.redirect_uri),
            "explicit": params.redirect_uri_provided_explicitly,
            "code_challenge": params.code_challenge,
            "scopes": params.scopes or [SCOPE],
            "state": params.state,
            "resource": params.resource,
        }
        return f"{PUBLIC_BASE_URL}/oauth/consent?request={_requests.dumps(request)}"

    async def load_authorization_code(self, client: OAuthClientInformationFull, authorization_code: str):
        def work(db: Session):
            row = db.get(OAuthCode, hash_secret(authorization_code))
            if row is None or row.client_id != client.client_id:
                return None
            return AuthorizationCode(
                code=authorization_code,
                scopes=row.scopes.split(),
                expires_at=row.expires_at.timestamp(),
                client_id=row.client_id,
                code_challenge=row.code_challenge,
                redirect_uri=AnyUrl(row.redirect_uri),  # native apps use a custom scheme (RFC 8252)
                redirect_uri_provided_explicitly=row.redirect_uri_provided_explicitly,
                resource=row.resource,
                subject=str(row.user_id),
            )

        return await _db(work)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull, authorization_code):
        def work(db: Session):
            row = db.get(OAuthCode, hash_secret(authorization_code.code))
            if row is None:  # already used
                raise TokenError("invalid_grant", "authorization code already used")
            user_id = row.user_id
            db.delete(row)  # codes are single-use
            return _issue(
                db, client.client_id, user_id, authorization_code.scopes, row.resource, secrets.token_hex(16)
            )

        return await _db(work)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str):
        def work(db: Session):
            row = db.scalar(
                select(TokenRow).where(
                    TokenRow.token_hash == hash_secret(refresh_token), TokenRow.kind == "refresh"
                )
            )
            if row is None or row.client_id != client.client_id:
                return None
            if row.revoked_at is not None:
                # A rotated-out refresh token came back: it may have been stolen. End the whole grant.
                revoke_grant(db, row.grant_id)
                db.commit()
                return None
            if row.expires_at < utcnow():
                return None
            return RefreshToken(
                token=refresh_token,
                client_id=row.client_id,
                scopes=row.scopes.split(),
                expires_at=int(row.expires_at.timestamp()),
                resource=row.resource,
                subject=str(row.user_id),
            )

        return await _db(work)

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token, scopes: list[str]
    ):
        def work(db: Session):
            row = db.scalar(select(TokenRow).where(TokenRow.token_hash == hash_secret(refresh_token.token)))
            if row is None or row.revoked_at is not None:
                raise TokenError("invalid_grant", "refresh token is no longer valid")
            # Rotate: the old refresh token and any access tokens of this grant stop working.
            revoke_grant(db, row.grant_id)
            return _issue(
                db, client.client_id, row.user_id, scopes or row.scopes.split(), row.resource, row.grant_id
            )

        return await _db(work)

    async def load_access_token(self, token: str) -> AccessToken | None:
        return await _db(lambda db: access_token_info(db, token))

    async def revoke_token(self, token) -> None:
        def work(db: Session):
            row = db.scalar(select(TokenRow).where(TokenRow.token_hash == hash_secret(token.token)))
            if row is not None:
                revoke_grant(db, row.grant_id)
                db.commit()

        await _db(work)


def access_token_info(db: Session, token: str) -> AccessToken | None:
    row = db.scalar(
        select(TokenRow).where(TokenRow.token_hash == hash_secret(token), TokenRow.kind == "access")
    )
    if row is None or row.revoked_at is not None or row.expires_at < utcnow():
        return None
    now = utcnow()
    if row.last_used_at is None or now - row.last_used_at > timedelta(minutes=1):
        row.last_used_at = now
        db.commit()
    return AccessToken(
        token=token,
        client_id=row.client_id,
        scopes=row.scopes.split(),
        expires_at=int(row.expires_at.timestamp()),
        resource=row.resource,
        subject=str(row.user_id),
    )


def grant_for_bearer(db: Session, token: str) -> tuple[int, bool] | None:
    """(user id, read-only) for a valid access token issued for this MCP server, or None."""
    info = access_token_info(db, token)
    if info is None:
        return None
    if info.resource and info.resource.rstrip("/") != RESOURCE:
        return None  # issued for a different resource (RFC 8707)
    if SCOPE in info.scopes:
        return int(info.subject), False
    if READ_SCOPE in info.scopes:
        return int(info.subject), True
    return None


# --- Consent ---------------------------------------------------------------------


class ConsentError(Exception):
    pass


def read_request(value: str) -> dict:
    try:
        return _requests.loads(value, max_age=REQUEST_TTL_SECONDS)
    except SignatureExpired as error:
        raise ConsentError("This sign-in request has expired. Start connecting again from Claude.") from error
    except BadSignature as error:
        raise ConsentError(
            "This sign-in request is not valid. Start connecting again from Claude."
        ) from error


def client_name(db: Session, client_id: str) -> str:
    row = db.get(OAuthClient, client_id)
    return (row.client_name if row else "") or "An MCP client"


def approve(db: Session, request: dict, user_id: int, read_only: bool = False) -> str:
    """Store a single-use code and return where to send the browser."""
    code = secrets.token_urlsafe(32)
    db.add(
        OAuthCode(
            code_hash=hash_secret(code),
            client_id=request["client_id"],
            user_id=user_id,
            redirect_uri=request["redirect_uri"],
            redirect_uri_provided_explicitly=request["explicit"],
            code_challenge=request["code_challenge"],
            scopes=READ_SCOPE if read_only else " ".join(request["scopes"]),
            resource=request.get("resource"),
            expires_at=utcnow() + CODE_TTL,
        )
    )
    db.commit()
    return construct_redirect_uri(request["redirect_uri"], code=code, state=request.get("state"))


def deny_url(request: dict) -> str:
    return construct_redirect_uri(
        request["redirect_uri"],
        error="access_denied",
        error_description="The user declined",
        state=request.get("state"),
    )


def connected_apps(db: Session, user_id: int) -> list[dict]:
    """One entry per live grant, newest first."""
    rows = db.scalars(
        select(TokenRow).where(
            TokenRow.user_id == user_id,
            TokenRow.kind == "refresh",
            TokenRow.revoked_at.is_(None),
            TokenRow.expires_at > utcnow(),
        )
    )
    apps = []
    for row in rows:
        last = db.scalar(
            select(TokenRow.last_used_at)
            .where(TokenRow.grant_id == row.grant_id, TokenRow.last_used_at.is_not(None))
            .order_by(TokenRow.last_used_at.desc())
            .limit(1)
        )
        apps.append(
            {
                "grant_id": row.grant_id,
                "client": client_name(db, row.client_id),
                "read_only": SCOPE not in row.scopes.split(),
                "since": row.created_at,
                "last_used": last,
            }
        )
    return sorted(apps, key=lambda a: a["since"], reverse=True)


def revoke_user_grant(db: Session, user_id: int, grant_id: str) -> bool:
    exists = db.scalar(
        select(TokenRow.id).where(TokenRow.grant_id == grant_id, TokenRow.user_id == user_id).limit(1)
    )
    if exists is None:
        return False
    revoke_grant(db, grant_id)
    db.commit()
    return True


def routes() -> list:
    issuer = AnyHttpUrl(PUBLIC_BASE_URL)
    auth = create_auth_routes(
        HisaabOAuthProvider(),
        issuer_url=issuer,
        service_documentation_url=AnyHttpUrl(f"{PUBLIC_BASE_URL}/connect"),
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]
        ),
        revocation_options=RevocationOptions(enabled=True),
    )
    resource = create_protected_resource_routes(
        resource_url=AnyHttpUrl(RESOURCE),
        authorization_servers=[issuer],
        scopes_supported=[SCOPE],
        resource_name="Hisaab invoices",
        resource_documentation=AnyHttpUrl(f"{PUBLIC_BASE_URL}/connect"),
    )
    return auth + resource


def www_authenticate(error: str | None = None) -> str:
    value = f'Bearer resource_metadata="{RESOURCE_METADATA_URL}", scope="{SCOPE}"'
    if error:
        value += f', error="{error}"'
    return value
