"""Sending email through the SMTP server of the settings (ARCANE_SMTP_*; config.email_problems checks them at startup).

Used for Settings > EMAIL's verification PIN (email_connect.py). smtplib runs in a worker thread so the event loop
keeps serving. The password goes only to the server's AUTH; it is never logged (Settings keeps it out of its repr,
the admin settings view masks it). Failures raise MailError with a message that names no secret.
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from arcane_server.config import Settings

log = logging.getLogger(__name__)

TIMEOUT_S = 20  # connect / each command (real time: infrastructure)


class MailError(RuntimeError):
    """The mail could not be handed to the SMTP server."""


def message(settings: Settings, to: str, subject: str, body: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=settings.smtp_from.rpartition("@")[2].strip("> ") or None)
    msg.set_content(body)
    return msg


def _send(settings: Settings, msg: EmailMessage) -> None:
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=TIMEOUT_S) as smtp:
            if settings.smtp_starttls:
                smtp.starttls(context=ssl.create_default_context())
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as e:  # SMTPException covers auth / refused recipients
        raise MailError(f"SMTP {settings.smtp_host}:{settings.smtp_port}: {type(e).__name__}: "
                        f"{getattr(e, 'smtp_error', e)!s:.200}") from None


async def send(settings: Settings, to: str, subject: str, body: str) -> None:
    """Hand one plain-text mail to the SMTP server (MailError when it cannot be)."""
    await asyncio.to_thread(_send, settings, message(settings, to, subject, body))
