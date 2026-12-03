"""Sign-in, sign-out, passwords, step-up approvals, and the people who may use the dashboard.

  /admin/api/auth/*    public where it has to be (state, setup, login, code), otherwise signed in
  /admin/api/users/*   admins manage agents; only the owner adds or changes owners and admins
"""
from __future__ import annotations

import hmac
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..models import ROLES, TeamMember, User, utcnow
from ..security import bind_actor, has_users, require_admin, require_staff, require_stepup, stepup_required
from ..services import activity, alerts, auth, team
from ..utils.phone import normalize_phone

router = APIRouter(prefix="/admin/api/auth")
users = APIRouter(prefix="/admin/api/users")

USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,39}$")


def _fail(e: auth.AuthError):
    raise HTTPException(e.status, str(e)) from None


def _session_out(token: str, user: User) -> dict:
    return {"token": token, "user": auth.to_dict(user)}


# ---------------- public ----------------
@router.get("/state")
async def auth_state(request: Request, db: AsyncSession = Depends(get_db)):
    """What the sign-in page should show: first-time setup, or the normal sign-in."""
    return {"needs_setup": not await has_users(db), "otp_channel": get_settings().otp_channel}


class SetupIn(BaseModel):
    admin_key: str
    name: str
    username: str
    phone: str
    email: str = ""
    password: str


@router.post("/setup")
async def setup_owner(body: SetupIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Create the first owner. Needs the ADMIN_KEY from .env; once done, that key opens nothing."""
    bind_actor(request, None, name="setup")
    if not auth.ip_allowed("setup:" + (request.client.host if request.client else "")):
        raise HTTPException(429, "Too many attempts from this address. Wait 10 minutes.")
    if await has_users(db):
        raise HTTPException(409, "The owner account already exists. Sign in instead.")
    if not hmac.compare_digest(body.admin_key.strip(), get_settings().admin_key):
        await activity.record("security", "setup_refused", ok=False, detail={"why": "wrong admin key"})
        raise HTTPException(401, "That admin key is not the one set as ADMIN_KEY on the server.")
    values = _clean_person(name=body.name, username=body.username, phone=body.phone, email=body.email,
                           role="owner", need_phone=True)
    problem = auth.password_problem(body.password, name=values["name"], username=values["username"])
    if problem:
        raise HTTPException(400, problem)
    owner = User(**values, role="owner", password_hash=auth.hash_password(body.password),
                 password_changed_at=utcnow())
    db.add(owner)
    await db.flush()
    bind_actor(request, owner)
    await activity.record("people", "owner_created", target=owner.username, detail=auth.to_dict(owner))
    token = await auth._open_session(db, owner, request.headers.get("x-device-id", ""))
    return _session_out(token, owner)


class LoginIn(BaseModel):
    login: str
    password: str
    device_id: str = ""


@router.post("/login")
async def login(body: LoginIn, request: Request, db: AsyncSession = Depends(get_db)):
    bind_actor(request, None, name=(body.login or "")[:60] or "anonymous")
    if not auth.ip_allowed(request.client.host if request.client else ""):
        await activity.record("security", "sign_in_throttled", ok=False, detail={"login": body.login[:60]})
        raise HTTPException(429, "Too many sign-in attempts from this address. Wait 10 minutes.")
    try:
        res = await auth.login(db, body.login, body.password, body.device_id)
    except auth.AuthError as e:
        await db.commit()  # keep the failed-attempt count even though we answer with an error
        _fail(e)
    if res.token:
        return _session_out(res.token, res.user)
    return {"otp_required": True, "challenge_id": res.challenge_id, "sent_to": res.sent_to}


class CodeIn(BaseModel):
    challenge_id: str
    code: str
    device_id: str = ""


@router.post("/otp")
async def finish_login(body: CodeIn, request: Request, db: AsyncSession = Depends(get_db)):
    bind_actor(request, None)
    if not auth.ip_allowed(request.client.host if request.client else ""):
        raise HTTPException(429, "Too many attempts from this address. Wait 10 minutes.")
    try:
        res = await auth.finish_login(db, body.challenge_id, body.code, body.device_id)
    except auth.AuthError as e:
        await db.commit()
        _fail(e)
    return _session_out(res.token, res.user)


# ---------------- signed in ----------------
@router.get("/me")
async def me(user: User | None = Depends(require_staff)):
    if user is None:
        return {"user": {"id": None, "role": "owner", "name": "Admin key (setup)", "username": "setup"}, "setup": True}
    return {"user": auth.to_dict(user), "setup": False}


@router.post("/logout")
async def logout(request: Request, user: User | None = Depends(require_staff), db: AsyncSession = Depends(get_db)):
    token = (request.headers.get("authorization") or "")[7:].strip()
    await auth.logout(db, token)
    await activity.record("auth", "signed_out", target=user.username if user else None)
    return {"ok": True}


class PasswordIn(BaseModel):
    current: str
    new: str


@router.post("/password")
async def change_password(body: PasswordIn, request: Request, user: User | None = Depends(require_staff),
                          db: AsyncSession = Depends(get_db)):
    if user is None:
        raise HTTPException(400, "Create the owner account first.")
    if not auth.verify_password(body.current, user.password_hash):
        raise HTTPException(400, "Your current password is wrong.")
    problem = auth.password_problem(body.new, name=user.name, username=user.username)
    if problem:
        raise HTTPException(400, problem)
    user.password_hash = auth.hash_password(body.new)
    user.password_changed_at = utcnow()
    user.must_change_password = False
    await auth.end_sessions(db, user.id)  # every other browser signs out
    await activity.record("security", "password_changed", target=user.username)
    await alerts.notify(f"Password changed: {user.name}", f"{user.name} ({user.role}) changed their password. All "
                        "their other sign-ins were ended.", level="info", topic="security")
    token = await auth._open_session(db, user, request.headers.get("x-device-id", ""))
    return _session_out(token, user)


class StepStartIn(BaseModel):
    action: str
    password: str


@router.post("/stepup/start")
async def stepup_start(body: StepStartIn, user: User | None = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    if user is None:
        raise HTTPException(400, "Create the owner account first.")
    try:
        cid, where = await auth.stepup_start(db, user, body.action, body.password)
    except auth.AuthError as e:
        await db.commit()
        _fail(e)
    return {"challenge_id": cid, "sent_to": where, "what": auth.STEPUP_ACTIONS[body.action]}


class StepFinishIn(BaseModel):
    action: str
    challenge_id: str
    code: str


@router.post("/stepup/finish")
async def stepup_finish(body: StepFinishIn, user: User | None = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    if user is None:
        raise HTTPException(400, "Create the owner account first.")
    try:
        token = await auth.stepup_finish(db, user, body.challenge_id, body.code, body.action)
    except auth.AuthError as e:
        await db.commit()
        _fail(e)
    return {"stepup_token": token}


@router.get("/actions")
async def stepup_actions(user: User | None = Depends(require_admin)):
    return auth.STEPUP_ACTIONS


# ---------------- people ----------------
def _clean_person(*, name: str, username: str, phone: str, email: str, role: str, need_phone: bool) -> dict:
    name = " ".join((name or "").split())[:120]
    if not name:
        raise HTTPException(400, "Give the person's name.")
    username = (username or "").strip().lower()
    if not USERNAME.match(username):
        raise HTTPException(400, "User ID: 3-40 characters, lowercase letters, numbers, dot, dash or underscore.")
    out: dict = {"name": name, "username": username, "email": (email or "").strip() or None, "phone": None}
    if out["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", out["email"]):
        raise HTTPException(400, "That email address does not look right.")
    if phone and phone.strip():
        p = normalize_phone(phone)
        if not p.ok:
            raise HTTPException(400, "Phone: a 10-digit Indian mobile number, or 91 followed by it.")
        out["phone"] = p.phone
    if need_phone and not out["phone"]:
        raise HTTPException(400, "Owners and admins sign in with their phone number: it is required.")
    if role in ("owner", "admin") and not out["email"]:
        raise HTTPException(400, "Owners and admins need an email too: sign-in codes fall back to it when WhatsApp "
                                 "cannot deliver.")
    return out


@users.get("")
async def list_users(user: User | None = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(User).order_by(User.role, User.name))).scalars().all()
    return [auth.to_dict(u) for u in rows]


class UserIn(BaseModel):
    role: str = "agent"
    name: str
    username: str
    phone: str = ""
    email: str = ""
    password: str = ""
    active: bool = True


async def _guard_role_change(user: User | None, role: str, request: Request) -> None:
    """Agents: any admin. Owners and admins: only the owner, and only with password + code."""
    if role == "agent":
        return
    if user is not None and user.role != "owner":
        raise HTTPException(403, "Only the owner can add or change owners and admins.")
    if user is not None and not auth.use_stepup(request.headers.get("x-stepup-token", ""), user.id, "change_admin"):
        raise stepup_required("change_admin")


@users.post("")
async def create_user(body: UserIn, request: Request, user: User | None = Depends(require_admin),
                      db: AsyncSession = Depends(get_db)):
    if body.role not in ROLES:
        raise HTTPException(400, f"Role must be one of {', '.join(ROLES)}.")
    await _guard_role_change(user, body.role, request)
    values = _clean_person(name=body.name, username=body.username, phone=body.phone, email=body.email, role=body.role,
                           need_phone=body.role != "agent")
    if await db.scalar(select(User).where(User.username == values["username"])):
        raise HTTPException(409, "That user ID is taken.")
    if values["phone"] and await db.scalar(select(User).where(User.phone == values["phone"])):
        raise HTTPException(409, "Someone already signs in with that phone number.")
    problem = auth.password_problem(body.password, name=values["name"], username=values["username"])
    if problem:
        raise HTTPException(400, "Starting password: " + problem)
    member_id = None
    if body.role == "agent":  # an agent is someone a chat can be handed to
        existing = await db.scalar(select(TeamMember).where(TeamMember.name == values["name"]))
        try:
            member = existing or await team.save(db, None, {"name": values["name"], "note": "dashboard employee"})
        except team.TeamError as e:
            raise HTTPException(400, str(e)) from None
        member_id = member.id
    row = User(**values, role=body.role, password_hash=auth.hash_password(body.password), team_member_id=member_id,
               active=body.active, must_change_password=True, password_changed_at=utcnow())
    db.add(row)
    await db.flush()
    await activity.record("people", "user_created", target=row.username, detail=auth.to_dict(row))
    if body.role != "agent":
        await alerts.notify(f"New {body.role} account: {row.name}", f"Created by {activity.current.get().name}.",
                            level="warning", topic="security")
    return auth.to_dict(row)


class UserEdit(BaseModel):
    name: str | None = None
    phone: str | None = None
    email: str | None = None
    role: str | None = None
    active: bool | None = None
    password: str | None = None  # an admin setting a new starting password
    unlock: bool = False


@users.put("/{user_id}")
async def edit_user(user_id: int, body: UserEdit, request: Request, user: User | None = Depends(require_admin),
                    db: AsyncSession = Depends(get_db)):
    row = await db.get(User, user_id)
    if row is None:
        raise HTTPException(404, "No such person.")
    before = auth.to_dict(row)
    if row.role != "agent" or (body.role and body.role != "agent"):
        await _guard_role_change(user, body.role or row.role, request)
    if body.role and body.role not in ROLES:
        raise HTTPException(400, f"Role must be one of {', '.join(ROLES)}.")
    if row.role == "owner" and ((body.role and body.role != "owner") or body.active is False):
        owners = (await db.execute(select(User).where(User.role == "owner", User.active.is_(True)))).scalars().all()
        if len(owners) <= 1:
            raise HTTPException(400, "This is the only owner. Make someone else owner first.")
    merged = _clean_person(name=body.name if body.name is not None else row.name, username=row.username,
                           phone=body.phone if body.phone is not None else (row.phone or ""),
                           email=body.email if body.email is not None else (row.email or ""),
                           role=body.role or row.role, need_phone=(body.role or row.role) != "agent")
    row.name, row.phone, row.email = merged["name"], merged["phone"], merged["email"]
    if body.role:
        row.role = body.role
    if body.active is not None:
        row.active = body.active
        if not body.active:
            await auth.end_sessions(db, row.id)
    if body.password:
        problem = auth.password_problem(body.password, name=row.name, username=row.username)
        if problem:
            raise HTTPException(400, problem)
        row.password_hash = auth.hash_password(body.password)
        row.must_change_password = True
        row.password_changed_at = utcnow()
        await auth.end_sessions(db, row.id)
    if body.unlock:
        row.locked_until = None
        row.failed_attempts = 0
    after = auth.to_dict(row)
    await activity.record("people", "user_changed", target=row.username,
                          detail={"before": before, "after": after, "password_reset": bool(body.password)})
    if row.role != "agent" or before["role"] != "agent":
        await alerts.notify(f"Account changed: {row.name} ({row.role})", f"Changed by {activity.current.get().name}.",
                            level="warning", topic="security")
    return after


@users.delete("/{user_id}")
async def delete_user(user_id: int, user: User | None = Depends(require_stepup("delete_user")),
                      db: AsyncSession = Depends(get_db)):
    row = await db.get(User, user_id)
    if row is None:
        raise HTTPException(404, "No such person.")
    if row.role == "owner":
        raise HTTPException(400, "An owner cannot be removed. Change their role first (only another owner can).")
    if row.role == "admin" and user is not None and user.role != "owner":
        raise HTTPException(403, "Only the owner can remove an admin.")
    if user is not None and row.id == user.id:
        raise HTTPException(400, "You cannot remove yourself.")
    await auth.end_sessions(db, row.id)
    info = auth.to_dict(row)
    await db.delete(row)
    await activity.record("people", "user_removed", target=info["username"], detail=info)
    await alerts.notify(f"Access removed: {info['name']} ({info['role']})",
                        f"Removed by {activity.current.get().name}.", level="warning", topic="security")
    return {"ok": True}
