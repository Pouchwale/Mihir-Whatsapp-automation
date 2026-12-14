"""Who may use the dashboard, and how they prove it.

  owner / admin   phone number (or user ID) + password + a one-time code sent to their WhatsApp
                  (email when WhatsApp cannot deliver it)
  agent           old employee accounts - can no longer sign in (employees work in WATI)

Passwords are stored as scrypt hashes, session tokens and one-time codes as SHA-256 hashes: a copy of
the database lets nobody sign in. Wrong passwords or codes lock the account for a while and email
everyone on the security alert list. A sign-in from a browser the person has not used before is
reported the same way.

Dangerous actions (bot Live/Offline, restoring a backup, removing a person...) need the password and
a fresh code again - "step-up" - and the approval is good for that one action, once, for 5 minutes.

Until the first owner account exists, the ADMIN_KEY from .env still opens the dashboard so that the
owner can be created. From then on it opens nothing.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass
from datetime import timedelta

import structlog
from sqlalchemy import func, select, update

from ..config import get_settings
from ..models import AuthSession, OtpChallenge, User, utcnow
from ..utils.phone import normalize_phone
from . import activity, alerts, mailer

log = structlog.get_logger(__name__)

OTP_TTL = timedelta(minutes=5)
OTP_MAX_TRIES = 5
STEPUP_TTL_S = 300
MIN_PASSWORD = 10

# dangerous actions that need password + code each time, with what the approval screen says
STEPUP_ACTIONS = {
    "bot_live": "switch the bot LIVE (customers will get replies)",
    "bot_offline": "switch the bot OFFLINE (customers will get no replies)",
    "workflows_live": "switch the Workflow bot LIVE (workflows answer customers)",
    "workflows_offline": "switch the Workflow bot OFFLINE (no workflow answers customers)",
    "orderbot_live": "switch the order-status bot LIVE",
    "orderbot_offline": "switch the order-status bot OFFLINE (only workflows answer customers)",
    "restore_backup": "restore the database from a backup (current data is replaced)",
    "delete_user": "remove a person's access",
    "change_admin": "add or change an owner / admin account",
    "delete_workflow": "delete a workflow",
    "reset_settings": "reset saved connection settings to the .env values",
}


class AuthError(Exception):
    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.status = status


# ---------------- passwords ----------------
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt_b64, dk_b64 = stored.split("$")
        dk = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt_b64), n=int(n), r=int(r), p=int(p),
                            dklen=len(base64.b64decode(dk_b64)))
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except (ValueError, TypeError):
        return False


def password_problem(password: str, *, name: str = "", username: str = "") -> str:
    if len(password or "") < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    if password.isdigit() or password.isalpha():
        return "Mix letters with numbers or symbols."
    low = password.lower()
    for word in (name, username, "password", "pouchwale", "123456"):
        if word and len(word) >= 4 and word.lower() in low:
            return "Do not use your name, your user ID or a common word in the password."
    return ""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------- users ----------------
async def user_count(db) -> int:
    return (await db.scalar(select(func.count(User.id)))) or 0


async def find_by_login(db, login: str) -> User | None:
    """An admin types their phone number (any format) or user ID; an agent types their user ID."""
    login = (login or "").strip()
    if not login:
        return None
    row = await db.scalar(select(User).where(func.lower(User.username) == login.lower()))
    if row is not None:
        return row
    phone = normalize_phone(login)
    if phone.ok:
        return await db.scalar(select(User).where(User.phone == phone.phone))
    return None


def is_admin(user: User | None) -> bool:
    return user is not None and user.role in ("owner", "admin")


def to_dict(u: User) -> dict:
    return {"id": u.id, "role": u.role, "username": u.username, "name": u.name, "phone": u.phone, "email": u.email,
            "team_member_id": u.team_member_id, "active": u.active,
            "locked": bool(u.locked_until and u.locked_until > utcnow()),
            "locked_until": u.locked_until.isoformat() if u.locked_until else None,
            "must_change_password": u.must_change_password,
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None}


# ---------------- failed attempts and lockout ----------------
async def _fail(db, user: User, why: str) -> None:
    s = get_settings()
    user.failed_attempts = (user.failed_attempts or 0) + 1
    await activity.record("auth", "sign_in_failed", target=user.username, ok=False,
                          detail={"why": why, "attempt": user.failed_attempts})
    if user.failed_attempts >= s.login_max_attempts:
        user.locked_until = utcnow() + timedelta(minutes=s.lockout_minutes)
        user.failed_attempts = 0
        ip = activity.current.get().ip or "unknown"
        await activity.record("security", "account_locked", target=user.username, ok=False,
                              detail={"minutes": s.lockout_minutes, "after": why})
        await alerts.notify(f"Account locked: {user.name} ({user.username})",
                            f"{s.login_max_attempts} wrong attempts in a row ({why}), last from IP {ip}. "
                            f"Locked for {s.lockout_minutes} minutes. If this was not {user.name}, someone is "
                            "trying to get in.", level="error", topic="security")


def _check_lock(user: User) -> None:
    if not user.active:
        raise AuthError("This account is switched off. Ask an admin.", 403)
    if user.locked_until and user.locked_until > utcnow():
        mins = max(1, int((user.locked_until - utcnow()).total_seconds() // 60) + 1)
        raise AuthError(f"Too many wrong attempts. This account is locked for about {mins} more minute(s).", 423)


# per-IP brake on sign-in attempts, before any account is even looked up
_ip_hits: dict[str, list[float]] = {}


def ip_allowed(ip: str, limit: int = 30, window_s: int = 600) -> bool:
    now = time.monotonic()
    hits = [t for t in _ip_hits.get(ip, []) if now - t < window_s]
    hits.append(now)
    _ip_hits[ip] = hits
    return len(hits) <= limit


def reset_ip_limits() -> None:
    _ip_hits.clear()


# ---------------- one-time codes ----------------
_last_codes: dict[str, str] = {}  # dev / tests only: the code a "console" delivery would have shown


def last_code_for_tests(challenge_id: str) -> str | None:
    return _last_codes.get(challenge_id)


async def _deliver_code(user: User, code: str, purpose: str) -> str:
    """Send the code. Returns the channel used. WhatsApp first (when chosen and a template is set),
    email when WhatsApp fails or is not set up, the server log only in development."""
    from . import bot_mode  # lazy: bot_mode imports wati
    from .wati import wati

    s = get_settings()
    what = "sign in" if purpose == "login" else "approve: " + STEPUP_ACTIONS.get(purpose.split(":", 1)[-1], purpose)
    errors: list[str] = []
    if s.otp_channel == "whatsapp" and user.phone and s.otp_template_name and not wati.mocked:
        try:
            with bot_mode.system_message():
                await wati.send_template_message(user.phone, s.otp_template_name, {s.otp_template_param or "1": code},
                                                 "admin-otp")
            return "whatsapp"
        except Exception as e:  # noqa: BLE001 - fall through to email
            errors.append(f"WhatsApp: {e}")
            log.warning("otp_whatsapp_failed", user=user.username, error=str(e))
    to = otp_emails(s) or ([user.email] if user.email else [])
    if to and not mailer.configured(s):
        # a shared inbox gets everyone's codes: say whose this one is
        who = f" for {user.name} ({user.username})" if otp_emails(s) else ""
        problems = []
        for addr in to:
            problem = await mailer.send(addr, f"Your sign-in code: {code}",
                                        f"The one-time code{who} to {what} on the PouchWale order bot is:\n\n    {code}\n\n"
                                        "It works once and expires in 5 minutes. If nobody asked for it, someone has "
                                        "this person's password - change it now and tell the owner.", topic="security")
            if problem:
                problems.append(f"{addr}: {problem}")
        if len(problems) < len(to):  # reached at least one inbox
            return "email"
        errors.append("Email: " + "; ".join(problems))
    from .preflight import ephemeral_host  # lazy: preflight reads many modules

    # Development only, on your own PC. On a hosted server the log is read by more people than the owner
    # (and kept), so a code written there is a second factor anyone with log access can use.
    if s.is_dev and not ephemeral_host():
        log.warning("otp_dev_console", user=user.username, code=code, note="development only - set up WhatsApp or email")
        return "console"
    raise AuthError("Could not send your code: " + ("; ".join(errors) or
                    "no WhatsApp template and no email are set up. Ask the owner to fix System -> Sign-in & security."), 503)


async def start_challenge(db, user: User, purpose: str) -> tuple[str, str]:
    """Create and send a code. Returns (challenge id, where it went, masked)."""
    # one live code per person and purpose: asking again replaces the previous one
    await db.execute(update(OtpChallenge).where(OtpChallenge.user_id == user.id, OtpChallenge.purpose == purpose,
                                                OtpChallenge.used.is_(False)).values(used=True))
    cid = secrets.token_hex(16)
    code = f"{secrets.randbelow(10**6):06d}"
    ch = OtpChallenge(id=cid, user_id=user.id, purpose=purpose, code_hash=_sha(cid + code),
                      expires_at=utcnow() + OTP_TTL, ip=activity.current.get().ip)
    db.add(ch)
    await db.flush()
    ch.channel = await _deliver_code(user, code, purpose)
    if ch.channel == "console":
        _last_codes[cid] = code
    await activity.record("auth", "code_sent", target=user.username, detail={"purpose": purpose, "channel": ch.channel})
    shared = otp_emails()
    email_to = (_mask_email(shared[0]) + (f" and {len(shared) - 1} more" if len(shared) > 1 else "")) if shared \
        else _mask_email(user.email)
    where = {"whatsapp": f"WhatsApp {_mask_phone(user.phone)}", "email": email_to,
             "console": "the server log (development mode)"}[ch.channel]
    return cid, where


async def check_challenge(db, challenge_id: str, code: str, purpose: str) -> User:
    ch = await db.get(OtpChallenge, (challenge_id or "")[:32])
    if ch is None or ch.used or ch.purpose != purpose:
        raise AuthError("That code request is no longer valid. Ask for a new code.")
    user = await db.get(User, ch.user_id)
    if user is None:
        raise AuthError("Unknown account.")
    _check_lock(user)
    if ch.expires_at < utcnow():
        ch.used = True
        raise AuthError("The code has expired. Ask for a new one.")
    ch.attempts += 1
    if not hmac.compare_digest(ch.code_hash, _sha(ch.id + (code or "").strip())):
        if ch.attempts >= OTP_MAX_TRIES:
            ch.used = True
        await _fail(db, user, "wrong one-time code")
        raise AuthError("Wrong code.")
    ch.used = True
    user.failed_attempts = 0
    return user


def _mask_phone(p: str | None) -> str:
    return f"…{p[-4:]}" if p else ""


def otp_emails(s=None) -> list[str]:
    """OTP_EMAIL_TO as a list of addresses (comma, semicolon or space separated)."""
    raw = (s or get_settings()).otp_email_to or ""
    return list(dict.fromkeys(a for a in re.split(r"[,;\s]+", raw) if "@" in a))


def _mask_email(e: str | None) -> str:
    if not e or "@" not in e:
        return ""
    name, dom = e.split("@", 1)
    return f"{name[:2]}…@{dom}"


# ---------------- sign-in ----------------
@dataclass
class LoginResult:
    token: str | None = None
    user: User | None = None
    challenge_id: str | None = None
    sent_to: str | None = None


async def login(db, login_name: str, password: str, device_id: str = "") -> LoginResult:
    user = await find_by_login(db, login_name)
    if user is None:
        verify_password(password or "", hash_password("timing-equaliser"))  # same time as a real check
        await activity.record("auth", "sign_in_failed", target=(login_name or "")[:60], ok=False,
                              detail={"why": "unknown user"})
        raise AuthError("Wrong user ID / phone number or password.")
    _check_lock(user)
    if not verify_password(password or "", user.password_hash):
        await _fail(db, user, "wrong password")
        raise AuthError("Wrong user ID / phone number or password.")
    if not is_admin(user):
        # Employees handle customers in WATI's own dashboard; this site has no employee sign-in.
        await activity.record("auth", "sign_in_failed", target=user.username, ok=False,
                              detail={"why": "employee sign-in is switched off"})
        raise AuthError("Employees reply to customers in the WATI dashboard. This site is for owners and "
                        "admins only.", 403)
    cid, where = await start_challenge(db, user, "login")
    return LoginResult(challenge_id=cid, sent_to=where, user=user)


async def finish_login(db, challenge_id: str, code: str, device_id: str = "") -> LoginResult:
    user = await check_challenge(db, challenge_id, code, "login")
    return LoginResult(token=await _open_session(db, user, device_id), user=user)


async def _open_session(db, user: User, device_id: str) -> str:
    s = get_settings()
    who = activity.current.get()
    token = secrets.token_urlsafe(32)
    now = utcnow()
    db.add(AuthSession(token_hash=_sha(token), user_id=user.id, created_at=now, last_seen_at=now,
                       expires_at=now + timedelta(hours=s.session_max_hours), ip=who.ip,
                       user_agent=(who.user_agent or "")[:255] or None))
    user.failed_attempts = 0
    user.last_login_at = now
    device = _sha(f"{user.id}:{device_id or who.user_agent or ''}")[:24]
    known = json.loads(user.known_devices or "[]")
    actor = activity.Actor(id=user.id, name=user.name, role=user.role, ip=who.ip, user_agent=who.user_agent)
    if device not in known:
        if known:  # the very first sign-in is not news
            await alerts.notify(f"New device sign-in: {user.name} ({user.role})",
                                f"{user.name} signed in from a browser not seen before.\nIP: {who.ip}\n"
                                f"Browser: {who.user_agent}\nIf this was not them, remove their access in "
                                "Security -> People and change the password.", level="warning", topic="security")
        user.known_devices = json.dumps((known + [device])[-20:])
    await activity.record("auth", "signed_in", target=user.username, actor=actor,
                          detail={"role": user.role, "new_device": device not in known})
    return token


async def session_user(db, token: str) -> User | None:
    if not token:
        return None
    row = await db.scalar(select(AuthSession).where(AuthSession.token_hash == _sha(token)))
    if row is None or row.revoked:
        return None
    now = utcnow()
    s = get_settings()
    if row.expires_at < now or (now - row.last_seen_at) > timedelta(minutes=s.session_idle_minutes):
        row.revoked = True
        return None
    user = await db.get(User, row.user_id)
    if user is None or not user.active or not is_admin(user):  # an old employee session ends here
        row.revoked = True
        return None
    if (now - row.last_seen_at).total_seconds() > 30:
        # Written by the background writer, not this request's transaction: a request that only reads
        # must not hold a write lock (SQLite would make a restore or the bot switch wait for it).
        sid = row.id

        async def touch() -> None:
            from ..db import session_scope

            async with session_scope() as s2:
                await s2.execute(update(AuthSession).where(AuthSession.id == sid).values(last_seen_at=now))

        activity.submit_write(touch)
    return user


async def logout(db, token: str) -> None:
    row = await db.scalar(select(AuthSession).where(AuthSession.token_hash == _sha(token or "")))
    if row is not None:
        row.revoked = True


async def end_sessions(db, user_id: int) -> None:
    """Sign a person out everywhere (password changed, access removed)."""
    await db.execute(update(AuthSession).where(AuthSession.user_id == user_id, AuthSession.revoked.is_(False))
                     .values(revoked=True))


# ---------------- step-up: password + code for one dangerous action ----------------
_stepups: dict[str, tuple[int, str, float]] = {}  # token -> (user id, action, expires monotonic)


async def stepup_start(db, user: User, action: str, password: str) -> tuple[str, str]:
    if action not in STEPUP_ACTIONS:
        raise AuthError("Unknown action.", 400)
    _check_lock(user)
    if not verify_password(password or "", user.password_hash):
        await _fail(db, user, f"wrong password approving {action}")
        raise AuthError("Wrong password.")
    return await start_challenge(db, user, f"action:{action}")


async def stepup_finish(db, user: User, challenge_id: str, code: str, action: str) -> str:
    who = await check_challenge(db, challenge_id, code, f"action:{action}")
    if who.id != user.id:
        raise AuthError("That code belongs to someone else.", 403)
    token = secrets.token_urlsafe(24)
    _stepups[token] = (user.id, action, time.monotonic() + STEPUP_TTL_S)
    await activity.record("security", "action_approved", target=action, detail={"what": STEPUP_ACTIONS[action]})
    return token


def use_stepup(token: str, user_id: int, action: str) -> bool:
    """Spend an approval. Single use: a second call with the same token fails."""
    item = _stepups.pop(token or "", None)
    if item is None:
        return False
    uid, act, until = item
    return uid == user_id and act == action and time.monotonic() < until
