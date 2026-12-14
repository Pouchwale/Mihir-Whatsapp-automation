"""Email: alerts to the addresses in System -> Alert emails, and the admin sign-in code fallback.

Three ways to send, chosen in System -> Alert emails:
  brevo / resend  an email service's HTTPS API (works on hosts that block mail ports, e.g. Render)
  smtp            any mail server (Google Workspace with an app password, your host's SMTP, ...)

Each address chooses its own topics, so the people who fix the data are not woken by a login alert
and security hears about every sign-in problem. One email per address: recipients never see each
other's addresses. Every attempt, sent or not, is written to email_log.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import smtplib
import ssl
from email.message import EmailMessage

import httpx
import structlog
from sqlalchemy import select

from ..config import get_settings
from ..db import session_scope
from ..models import ALERT_TOPICS, AlertRecipient, EmailLog

log = structlog.get_logger(__name__)

TOPIC_LABELS = {
    "data_failure": "Data import failed (first failure, and if retries do not fix it)",
    "data_recovered": "Data import recovered after a failure",
    "wati_status": "WhatsApp (WATI) connection down / back up",
    "security": "Security: failed sign-ins, lockouts, new devices, bad webhook calls, users and secrets changed",
    "bot_mode": "Bot switched Live / Offline",
    "backup": "Daily backup succeeded / failed, restores",
    "staff": "Employee activity: chats handed over, passed on, handed back",
    "system": "Errors inside the bot (a message could not be processed)",
    "order_updates": "Order auto-updates held for approval (too many changes at once) or failing",
}
assert set(TOPIC_LABELS) == set(ALERT_TOPICS)

_pending: set[asyncio.Task] = set()


class MailError(Exception):
    pass


def configured(s=None) -> str:
    """'' when email can be sent; otherwise what is missing, in words."""
    s = s or get_settings()
    if s.mail_provider == "none":
        return "No email service is set (System -> Alert emails)."
    if not s.mail_from:
        return "The 'from' address is empty (System -> Alert emails)."
    if s.mail_provider in ("brevo", "resend") and not s.mail_api_key:
        return f"The {s.mail_provider} API key is empty (System -> Alert emails)."
    if s.mail_provider == "smtp" and not s.smtp_host:
        return "The SMTP server is empty (System -> Alert emails)."
    return ""


async def _deliver(s, to: str, subject: str, text: str) -> None:
    if s.mail_provider == "brevo":
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post("https://api.brevo.com/v3/smtp/email", headers={"api-key": s.mail_api_key},
                             json={"sender": {"name": s.mail_from_name, "email": s.mail_from}, "to": [{"email": to}],
                                   "subject": subject, "textContent": text})
        if r.status_code >= 300:
            raise MailError(f"Brevo {r.status_code}: {r.text[:300]}")
    elif s.mail_provider == "resend":
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post("https://api.resend.com/emails", headers={"Authorization": f"Bearer {s.mail_api_key}"},
                             json={"from": f"{s.mail_from_name} <{s.mail_from}>", "to": [to], "subject": subject,
                                   "text": text})
        if r.status_code >= 300:
            raise MailError(f"Resend {r.status_code}: {r.text[:300]}")
    elif s.mail_provider == "smtp":
        await asyncio.to_thread(_smtp_send, s, to, subject, text)
    else:
        raise MailError(configured(s))


def _smtp_send(s, to: str, subject: str, text: str) -> None:
    msg = EmailMessage()
    msg["From"] = f"{s.mail_from_name} <{s.mail_from}>"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    ctx = ssl.create_default_context()
    gmail = _is_gmail(s.smtp_host)
    # Google shows an app password as "abcd efgh ijkl mnop"; it is the 16 letters without the spaces.
    password = s.smtp_password.replace(" ", "") if gmail else s.smtp_password
    try:
        if s.smtp_security == "ssl":
            with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ctx, timeout=20) as srv:
                if s.smtp_user:
                    srv.login(s.smtp_user, password)
                srv.send_message(msg)
        else:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as srv:
                if s.smtp_security == "starttls":
                    srv.starttls(context=ctx)
                if s.smtp_user:
                    srv.login(s.smtp_user, password)
                srv.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        raise MailError(smtp_problem(e, s.smtp_host, s.smtp_port)) from e


def _is_gmail(host: str) -> bool:
    return (host or "").strip().lower() in ("smtp.gmail.com", "smtp.googlemail.com")


def smtp_problem(e: Exception, host: str, port: int) -> str:
    """An SMTP failure in words the owner can act on, with the server's own message at the end."""
    raw = str(e)[:200]
    if isinstance(e, smtplib.SMTPAuthenticationError):
        if _is_gmail(host):
            return ("Gmail refused the sign-in. Use an App password (the 16 letters from "
                    "myaccount.google.com/apppasswords), not your normal Gmail password, and make sure 2-Step "
                    f"Verification is on for that Google account. ({raw})")
        return f"The mail server refused the user name or password. ({raw})"
    if isinstance(e, smtplib.SMTPSenderRefused):
        return f"The mail server would not send from this address - the From address must be the account you sign in with. ({raw})"
    if isinstance(e, (TimeoutError, ConnectionError, OSError)) and not isinstance(e, smtplib.SMTPException):
        where = f"{host}:{port}"
        if os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"):
            return (f"Could not connect to {where}. Render's free plan blocks outgoing email ports (25, 465, 587), "
                    f"so SMTP and Gmail only work on a paid Render plan. On the free plan use Brevo instead. ({raw})")
        return f"Could not connect to {where}. Check the server name and port, and that this network allows email. ({raw})"
    return f"SMTP: {raw}"


async def send(to: str, subject: str, text: str, *, topic: str | None = None, settings=None) -> str:
    """Send one email now. Returns '' when it went, otherwise the reason. Never raises."""
    s = settings or get_settings()
    subject = subject[:240]
    problem = configured(s)
    if not problem:
        try:
            await _deliver(s, to, subject, text)
        except Exception as e:  # noqa: BLE001 - the caller decides what a failed email means
            problem = str(e)[:500]
    from . import activity  # the shared background writer (see activity.submit_write)

    # The sent-email list is readable by every admin: a sign-in code in a subject must not be in it.
    subject = re.sub(r"(code:\s*)\d{4,8}", r"\1••••••", subject, flags=re.IGNORECASE)

    async def write() -> None:
        async with session_scope() as db:
            db.add(EmailLog(recipients=to, topic=topic, subject=subject, ok=not problem, error=problem or None))

    activity.submit_write(write)
    if problem:
        log.warning("email_not_sent", to=to, subject=subject, reason=problem)
    else:
        log.info("email_sent", to=to, subject=subject, topic=topic)
    return problem


async def recipients_for(topic: str) -> list[str]:
    async with session_scope() as db:
        rows = (await db.execute(select(AlertRecipient).where(AlertRecipient.active.is_(True)))).scalars().all()
    out = []
    for r in rows:
        try:
            topics = json.loads(r.topics or "[]")
        except ValueError:
            topics = []
        if topic in topics:
            out.append(r.email)
    return out


def _body(title: str, detail: str, level: str) -> str:
    from datetime import datetime, timedelta, timezone

    ist = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
    url = get_settings().public_base_url.rstrip("/")
    return (f"{title}\n\n{detail}\n\n"
            f"Level: {level}\nTime: {ist:%d %b %Y, %I:%M %p} IST\n"
            + (f"Dashboard: {url}/admin/\n" if url else "")
            + "\nYou receive this because your address is on the alert list for this kind of event "
              "(System -> Alert emails).")


async def notify_topic(topic: str, title: str, detail: str = "", level: str = "error") -> list[str]:
    """Email everyone who chose this topic. Returns the addresses tried."""
    to = await recipients_for(topic)
    subject = f"[{'ALERT' if level == 'error' else level.upper()}] {title}"
    text = _body(title, detail, level)
    for addr in to:
        await send(addr, subject, text, topic=topic)
    return to


def notify_topic_soon(topic: str, title: str, detail: str = "", level: str = "error") -> None:
    """Same, without making the caller wait for the mail server (a webhook must answer in a second)."""
    try:
        task = asyncio.get_running_loop().create_task(notify_topic(topic, title, detail, level))
    except RuntimeError:
        return
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def drain() -> None:
    """Tests and shutdown: wait for emails still being sent."""
    while _pending:
        await asyncio.gather(*list(_pending), return_exceptions=True)
