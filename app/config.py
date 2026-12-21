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

# Run Alembic migrations when the app starts (tests build tables directly instead).
MIGRATE_ON_START = os.getenv("MIGRATE_ON_START", "1") != "0"

# Sign-in options. Each one switches on only when its settings are present, so the
# app runs (with password sign-in for the demo) before anything is configured.
GITHUB_CLIENT_ID = os.getenv("GITHUB_CLIENT_ID", "").strip()
GITHUB_CLIENT_SECRET = os.getenv("GITHUB_CLIENT_SECRET", "").strip()
GITHUB_LOGIN_ENABLED = bool(GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET)

# Email (sign-in links and payment reminders) through Brevo's free plan.
BREVO_API_KEY = os.getenv("BREVO_API_KEY", "").strip()
MAIL_FROM = os.getenv("MAIL_FROM", "").strip()
MAIL_FROM_NAME = os.getenv("MAIL_FROM_NAME", "Hisaab").strip()
EMAIL_ENABLED = bool(BREVO_API_KEY and MAIL_FROM)

# The daily job (recurring invoices, reminders) is called by a scheduler with this secret.
CRON_SECRET = os.getenv("CRON_SECRET", "").strip()

LOG_FORMAT = os.getenv("LOG_FORMAT", "json" if IS_PRODUCTION else "text")
