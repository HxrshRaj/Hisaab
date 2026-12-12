"""Settings, read once from environment variables."""

import os

IS_RENDER = bool(os.getenv("RENDER"))

PUBLIC_BASE_URL = (
    os.getenv("PUBLIC_BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or "http://localhost:8000"
).rstrip("/")


def normalise_database_url(url: str) -> str:
    """Neon and Render hand out postgres:// URLs; SQLAlchemy needs the driver spelled out."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url.removeprefix(prefix)
    return url


DATABASE_URL = normalise_database_url(os.getenv("DATABASE_URL", "").strip() or "sqlite:///./hisaab.db")

IS_PRODUCTION = IS_RENDER or PUBLIC_BASE_URL.startswith("https://")

SECRET_KEY = os.getenv("SECRET_KEY", "")
if not SECRET_KEY:
    if IS_PRODUCTION:
        raise RuntimeError("SECRET_KEY must be set in production")
    SECRET_KEY = "local-development-only"

# Tests turn this off so each test starts with an empty database.
SEED_DEMO = os.getenv("SEED_DEMO", "1") != "0"

DEMO_EMAIL = "demo@hisaab.app"
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD") or "hisaab-demo-2026"
