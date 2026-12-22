"""docs/security/least-privilege.sql, run for real: what the app's own database role can and cannot do.

Needs Postgres (TEST_DATABASE_URL); roles don't exist in SQLite.
"""

import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ProgrammingError

from app import config, migrate

OWNER_URL = config.normalise_database_url(os.environ.get("TEST_DATABASE_URL") or "")
SQL = Path(__file__).resolve().parent.parent / "docs" / "security" / "least-privilege.sql"
DATABASE, PASSWORD = "hisaab_least_privilege", "only-in-this-test"

pytestmark = pytest.mark.skipif(not OWNER_URL.startswith("postgresql"), reason="needs Postgres")


@pytest.fixture(scope="module")
def urls():
    server = create_engine(OWNER_URL, isolation_level="AUTOCOMMIT")
    owner_url = make_url(OWNER_URL).set(database=DATABASE)

    def clean(connection):
        connection.execute(text(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)"))
        connection.execute(text("DROP ROLE IF EXISTS hisaab_app"))

    with server.connect() as connection:
        clean(connection)
        connection.execute(text(f"CREATE DATABASE {DATABASE}"))
    owner = create_engine(owner_url, isolation_level="AUTOCOMMIT")
    migrate.upgrade(create_engine(owner_url))
    with owner.connect() as connection:
        connection.exec_driver_sql(SQL.read_text(encoding="utf-8").replace("REPLACE_ME", PASSWORD))
    owner.dispose()
    yield owner_url, owner_url.set(username="hisaab_app", password=PASSWORD)
    with server.connect() as connection:
        clean(connection)
    server.dispose()


@pytest.fixture
def app_role(urls):
    engine = create_engine(urls[1])
    yield engine
    engine.dispose()


def test_the_app_role_can_use_rows(app_role):
    with app_role.begin() as connection:
        connection.execute(
            text("INSERT INTO audit_events (event, detail, ip, user_agent, at) VALUES ('t','','','',now())")
        )
        assert connection.scalar(text("SELECT count(*) FROM audit_events")) >= 1
        connection.execute(text("UPDATE users SET name = name"))
        connection.execute(text("DELETE FROM clients WHERE id = -1"))


@pytest.mark.parametrize(
    "statement",
    [
        "DROP TABLE invoices",
        "ALTER TABLE users ADD COLUMN extra text",
        "CREATE TABLE mine (id int)",
        "TRUNCATE invoices",
        "UPDATE audit_events SET detail = 'rewritten'",
        "DELETE FROM audit_events",
        "UPDATE alembic_version SET version_num = '0001'",
        "CREATE ROLE intruder",
    ],
)
def test_the_app_role_cannot_change_schema_or_history(app_role, statement):
    with (
        pytest.raises(ProgrammingError, match="permission denied|must be owner"),
        app_role.begin() as connection,
    ):
        connection.execute(text(statement))


def test_start_up_migrates_with_the_owner_role(urls, app_role, monkeypatch):
    owner = create_engine(urls[0])
    with owner.connect() as connection:
        migrate.command.downgrade(_attached(connection), "0002")
    owner.dispose()
    monkeypatch.setattr(config, "MIGRATION_DATABASE_URL", urls[0].render_as_string(hide_password=False))
    migrate.upgrade_on_start(app_role)
    assert migrate.current_revision(app_role) == migrate.head_revision()
    with app_role.connect() as connection:
        connection.execute(text("SELECT session_epoch FROM users"))


def _attached(connection):
    alembic = migrate.alembic_config()
    alembic.attributes["connection"] = connection
    return alembic
