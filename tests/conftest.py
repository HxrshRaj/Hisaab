import os

# Must be set before the app is imported. CI also runs the suite against PostgreSQL.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or "sqlite://"
os.environ.pop("PUBLIC_BASE_URL", None)
os.environ["SEED_DEMO"] = "0"

from decimal import Decimal  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import services  # noqa: E402
from app.auth import hash_password  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.validation import LineItemIn  # noqa: E402

PASSWORD = "correct horse battery"


@pytest.fixture
def db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        yield session


@pytest.fixture
def client(db):
    with TestClient(app) as test_client:
        yield test_client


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
