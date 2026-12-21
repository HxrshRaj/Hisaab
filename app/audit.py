"""The security audit log: sign-ins, connector links, OAuth consents, profile changes."""

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditEvent


def client_ip(request: Request | None) -> str:
    if request is None or request.client is None:
        return ""
    return request.client.host[:45]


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
