"""Sending email through Brevo's transactional API (free plan, no card).

When no provider is configured, nothing is sent and callers get False, so every email
feature degrades to "not available" instead of failing.
"""

import logging
from dataclasses import dataclass, field

import httpx

from app import config

logger = logging.getLogger("hisaab.mail")
BREVO_URL = "https://api.brevo.com/v3/smtp/email"


@dataclass
class Outbox:
    """Tests swap the sender for this to see what would have been sent."""

    sent: list[dict] = field(default_factory=list)

    def __call__(self, message: dict) -> bool:
        self.sent.append(message)
        return True


def _send_brevo(message: dict) -> bool:
    try:
        response = httpx.post(
            BREVO_URL,
            json=message,
            headers={"api-key": config.BREVO_API_KEY, "accept": "application/json"},
            timeout=15,
        )
    except httpx.HTTPError as error:
        logger.warning("Email not sent: %s", type(error).__name__)
        return False
    if response.status_code >= 300:
        logger.warning("Email not sent: Brevo answered %s", response.status_code)
        return False
    return True


sender = _send_brevo


def enabled() -> bool:
    return config.EMAIL_ENABLED or isinstance(sender, Outbox)


def show_links_on_page() -> bool:
    """Local development without an email provider shows sign-in links on the page instead."""
    return not config.IS_PRODUCTION and not enabled()


def send(to: str, subject: str, text: str, html: str, reply_to: str | None = None) -> bool:
    if not enabled():
        return False
    message = {
        "sender": {"name": config.MAIL_FROM_NAME, "email": config.MAIL_FROM or "noreply@hisaab.invalid"},
        "to": [{"email": to}],
        "subject": subject,
        "textContent": text,
        "htmlContent": html,
    }
    if reply_to:
        message["replyTo"] = {"email": reply_to}
    return sender(message)
