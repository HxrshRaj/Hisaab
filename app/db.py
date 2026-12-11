"""Engine and session setup for SQLite (local, tests) and PostgreSQL (production)."""

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import DATABASE_URL


def _make_engine(url: str):
    # hide_parameters keeps connector tokens out of database error logs.
    options: dict = {"hide_parameters": True}
    if url.startswith("sqlite"):
        options["connect_args"] = {"check_same_thread": False}
        if url in ("sqlite://", "sqlite:///:memory:"):
            options["poolclass"] = StaticPool
    else:
        # Neon suspends idle databases and its pooler rejects prepared statements.
        options |= {
            "pool_pre_ping": True,
            "pool_recycle": 300,
            "pool_size": 5,
            "connect_args": {"prepare_threshold": None},
        }
    return create_engine(url, **options)


engine = _make_engine(DATABASE_URL)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session
