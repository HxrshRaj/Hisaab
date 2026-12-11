"""Time helpers. Timestamps are stored in UTC; business dates are Indian dates."""

from datetime import UTC, date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")


def utcnow() -> datetime:
    return datetime.now(UTC)


def today() -> date:
    return utcnow().astimezone(IST).date()


def format_date(value: date) -> str:
    return f"{value.day} {value:%b %Y}"


def format_datetime(value: datetime) -> str:
    local = value.astimezone(IST)
    return f"{local.day} {local:%b %Y, %H:%M}"
