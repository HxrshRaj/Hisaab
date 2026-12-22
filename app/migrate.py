"""Bring the database schema up to date with Alembic when the app starts.

Databases created before Alembic was added (by SQLAlchemy create_all) have every
baseline table but no alembic_version table. Those are stamped as revision 0001
first, so only the later, additive migrations run on them.
"""

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import Engine

from app import config as config_module

logger = logging.getLogger("hisaab.migrate")
logging.getLogger("alembic").setLevel(logging.WARNING)
ROOT = Path(__file__).resolve().parent.parent
BASELINE = "0001"


def alembic_config() -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    return config


def head_revision() -> str:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def upgrade_on_start(engine: Engine) -> None:
    """Migrate with the owner role when one is configured, so the app's own role needs no DDL rights."""
    if not config_module.MIGRATION_DATABASE_URL:
        return upgrade(engine)
    owner = create_engine(config_module.MIGRATION_DATABASE_URL, hide_parameters=True)
    try:
        upgrade(owner)
    finally:
        owner.dispose()


def upgrade(engine: Engine) -> None:
    config = alembic_config()
    with engine.connect() as connection:
        tables = set(inspect(connection).get_table_names())
        config.attributes["connection"] = connection
        if "users" in tables and "alembic_version" not in tables:
            logger.info("Existing database without migration history: stamping baseline %s", BASELINE)
            command.stamp(config, BASELINE)
            connection.commit()
        before = MigrationContext.configure(connection).get_current_revision()
        command.upgrade(config, "head")
        after = MigrationContext.configure(connection).get_current_revision()
    if before != after:
        logger.info("Migrated database from %s to %s", before, after)
