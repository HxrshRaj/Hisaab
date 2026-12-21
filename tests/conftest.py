import os

# Must be set before the app is imported. CI also runs the suite against PostgreSQL.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or "sqlite://"
os.environ.pop("PUBLIC_BASE_URL", None)
os.environ["SEED_DEMO"] = "0"
os.environ["MIGRATE_ON_START"] = "0"

import base64  # noqa: E402
import json  # noqa: E402
from decimal import Decimal  # noqa: E402

import itsdangerous  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import services  # noqa: E402
from app.auth import hash_password  # noqa: E402
from app.config import SECRET_KEY  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.validation import LineItemIn  # noqa: E402

PASSWORD = "correct horse battery"


@pytest.fixture
def db():
    from app import mail
    from app.ratelimit import limiter

    limiter.reset()
    mail.sender = mail._send_brevo
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        yield session


# Posts from these paths are not forms, so they carry no CSRF token.
MACHINE_PATHS = ("/mcp", "/token", "/register", "/revoke", "/authorize", "/tasks/")


class FormClient(TestClient):
    """A test client that fills in the CSRF token for form posts, as a browser page would.

    Pass csrf=False to post without one.
    """

    def session_data(self) -> dict:
        cookie = self.cookies.get("hisaab_session")
        if not cookie:
            return {}
        signer = itsdangerous.TimestampSigner(SECRET_KEY)
        return json.loads(base64.b64decode(signer.unsign(cookie)))

    def csrf(self) -> str:
        if "csrf" not in self.session_data():
            self.get("/login")  # any page with a form starts the session's token
        return self.session_data()["csrf"]

    def request(self, method, url, *args, csrf=True, **kwargs):
        if method.upper() == "POST" and csrf and not str(url).startswith(MACHINE_PATHS):
            data = kwargs.get("data")
            if isinstance(data, list):
                kwargs["data"] = [*data, ("csrf_token", self.csrf())]
            elif isinstance(data, dict):
                kwargs["data"] = {"csrf_token": self.csrf(), **data}
            elif data is None and kwargs.get("json") is None and kwargs.get("content") is None:
                kwargs["data"] = {"csrf_token": self.csrf()}
        return super().request(method, url, *args, **kwargs)

    def post(self, url, *, csrf=True, **kwargs):
        return self.request("POST", url, csrf=csrf, **kwargs)


@pytest.fixture
def client(db):
    with FormClient(app) as test_client:
        yield test_client


@pytest.fixture
def outbox(monkeypatch):
    """Capture email instead of sending it."""
    from app import mail

    box = mail.Outbox()
    monkeypatch.setattr(mail, "sender", box)
    return box


def make_user(db, email: str, upi_id: str = "asha@okhdfcbank") -> User:
    user = User(
        name=email.split("@")[0],
        email=email,
        password_hash=hash_password(PASSWORD),
        business_name=f"{email.split('@')[0].title()} Studio",
        upi_id=upi_id,
        gstin="",
        address="",
        connector_token=services.new_token(),
    )
    db.add(user)
    db.commit()
    # The full MCP link secret, as Settings shows it once. Only its hash is in the database.
    user.mcp_token = services.create_connector_token(db, user, "Claude")
    return user


def item(description="Logo design", quantity="1", rupees="45000") -> LineItemIn:
    return LineItemIn(description=description, quantity=Decimal(quantity), unit_price_rupees=Decimal(rupees))


def make_invoice(db, user, status="sent", client_name="Acme Pvt Ltd", **kwargs):
    from app.clock import today

    kwargs.setdefault("line_items", [item()])
    kwargs.setdefault("due_date", today())
    return services.create_invoice(db, user, "human", client_name=client_name, status=status, **kwargs)


def login(client, user) -> None:
    response = client.post("/login", data={"email": user.email, "password": PASSWORD})
    assert response.status_code == 200, response.text


@pytest.fixture
def alice(db):
    return make_user(db, "alice@example.com")


@pytest.fixture
def bob(db):
    return make_user(db, "bob@example.com", upi_id="bob@oksbi")
