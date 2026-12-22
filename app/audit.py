"""The security audit log: sign-ins, connector links, OAuth consents, profile changes."""

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config
from app.models import AuditEvent


def client_ip(request: Request | None) -> str:
    """The client's IP for rate limiting and the audit log.

    With no trusted proxy (TRUSTED_PROXY_HOPS == 0) the direct peer is used and any
    X-Forwarded-For is ignored, so a client cannot forge its address. When trusted proxies
    sit in front, the address this many hops from the right of X-Forwarded-For is the one
    our own proxy appended; entries further left are client-supplied and never trusted.
    """
    if request is None:
        return ""
    peer = request.client.host[:45] if request.client else ""
    hops = config.TRUSTED_PROXY_HOPS
    if hops <= 0:
        return peer
    chain = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
    if len(chain) >= hops:
        return chain[-hops][:45]
    return peer  # header missing or shorter than the proxy chain: fall back to the peer


def record(
    db: Session, event: str, user_id: int | None = None, request: Request | None = None, detail: str = ""
) -> None:
    """Add an audit event to the session; the caller's commit saves it with the change it describes."""
    agent = request.headers.get("user-agent", "")[:200] if request is not None else ""
    db.add(
        AuditEvent(user_id=user_id, event=event, detail=detail[:500], ip=client_ip(request), user_agent=agent)
    )


def recent(db: Session, user_id: int, limit: int = 30) -> list[AuditEvent]:
    query = select(AuditEvent).where(AuditEvent.user_id == user_id).order_by(AuditEvent.id.desc())
    return list(db.scalars(query.limit(limit)))
