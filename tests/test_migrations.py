"""Alembic migrations: upgrading a database made before migrations existed, without losing data.

Runs on a separate SQLite file, and also on PostgreSQL when TEST_DATABASE_URL is set (CI).
"""

import os
from datetime import UTC, date, datetime

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext

from app import migrate, services
from app.db import Base, _make_engine

LEGACY_TOKEN = "legacy-connector-token-that-claude-already-has-0123456789"


@pytest.fixture
def engine(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        from app.config import normalise_database_url

        url = normalise_database_url(url)
    else:
        url = f"sqlite:///{tmp_path / 'legacy.db'}"
    eng = _make_engine(url)
    with eng.begin() as connection:
        Base.metadata.drop_all(connection)
        connection.execute(sa.text("DROP TABLE IF EXISTS alembic_version"))
    yield eng
    with eng.begin() as connection:
        Base.metadata.drop_all(connection)
        connection.execute(sa.text("DROP TABLE IF EXISTS alembic_version"))
    eng.dispose()


def build_legacy(engine):
    """The schema create_all built before Alembic (revision 0001), with no alembic_version table."""
    config = migrate.alembic_config()
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
        connection.execute(sa.text("DROP TABLE alembic_version"))
        connection.commit()
    now = datetime(2026, 11, 1, tzinfo=UTC)
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, email, password_hash, business_name, upi_id, gstin, address, "
                "connector_token, created_at) VALUES (1, 'Asha', 'asha@example.com', 'x', 'Studio Asha', "
                "'asha@okhdfcbank', '29ABCDE1234F1ZW', '', :token, :now)"
            ),
            {"token": LEGACY_TOKEN, "now": now},
        )
        connection.execute(
            sa.text(
                "INSERT INTO clients (id, user_id, name, email, gstin, address) "
                "VALUES (1, 1, 'Acme', 'ap@acme.in', '27AAPFU0939F1ZV', '')"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO invoices (id, user_id, client_id, number, slug, issue_date, due_date, status, "
                "currency, notes, gst_rate, created_by, created_at, updated_at) VALUES (1, 1, 1, "
                "'HSB-2026-0001', 'legacy-slug-0000000000', :issued, :due, 'sent', 'INR', '', 18, 'claude', "
                ":now, :now)"
            ),
            {"issued": date(2026, 11, 1), "due": date(2026, 11, 16), "now": now},
        )
        connection.execute(
            sa.text(
                "INSERT INTO line_items (id, invoice_id, description, quantity, unit_price_paise, position) "
                "VALUES (1, 1, 'Logo', 1000, 4500000, 0)"
            )
        )


def test_legacy_database_upgrades_and_keeps_working(engine):
    build_legacy(engine)
    migrate.upgrade(engine)
    assert migrate.current_revision(engine) == migrate.head_revision()

    from sqlalchemy.orm import sessionmaker

    from app.models import Invoice, User

    with sessionmaker(engine)() as db:
        # The connector link Claude already has still works, now checked by hash.
        assert services.user_id_for_connector_token(db, LEGACY_TOKEN) == 1
        user = db.get(User, 1)
        assert user.state_code == "29" and not user.email_verified and user.github_id is None
        invoice = db.get(Invoice, 1)
        # Invoices issued before stay as they were issued: CGST + SGST, same total.
        assert (invoice.number, invoice.tax_kind, invoice.totals.total) == ("HSB-2026-0001", "intra", 5310000)
        assert invoice.client.state_code == "27" and invoice.items[0].hsn_sac == ""
        # New invoices this financial year get the new numbering next to the old ones.
        assert services.next_number(db, user, date(2026, 12, 1)) == "HSB-2026-27-0001"

    migrate.upgrade(engine)  # running again on start-up does nothing
    assert migrate.current_revision(engine) == migrate.head_revision()


def test_models_match_the_migrations(engine):
    migrate.upgrade(engine)
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        diff = compare_metadata(context, Base.metadata)
    assert diff == [], diff


def test_downgrade_and_upgrade_again(engine):
    build_legacy(engine)
    migrate.upgrade(engine)
    config = migrate.alembic_config()
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0001")
        connection.commit()
    assert migrate.current_revision(engine) == "0001"
    migrate.upgrade(engine)
    assert migrate.current_revision(engine) == migrate.head_revision()
