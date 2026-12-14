"""Request guards for the dashboard API.

  require_admin   owner / admin (every existing admin endpoint uses this)
  require_owner   owner only (managing owners and admins)
  require_staff   anyone signed in, agents included (the Employee inbox)
  require_stepup  a fresh password + code approval for one named dangerous action

The browser sends the session token as `Authorization: Bearer <token>`. Until the first owner account
exists, the ADMIN_KEY header still works so that account can be created; after that it is refused.
"""
from __future__ import annotations

import ipaddress

import hmac

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .db import get_db
from .models import User
from .services import activity, auth

_has_users = False  # once true it stays true: the last owner can never be removed


async def has_users(db: AsyncSession) -> bool:
    global _has_users
    if not _has_users:
        _has_users = await auth.user_count(db) > 0
    return _has_users


def forget_user_cache() -> None:
    """Tests only."""
    global _has_users
    _has_users = False


def client_ip(request: Request) -> str:
    """The visitor's address. Render's edge (Cloudflare) sets CF-Connecting-IP itself, overwriting any
    value the visitor sent, whereas the leftmost X-Forwarded-For - what uvicorn's proxy headers give
    as request.client - is whatever the visitor chose to put there. Without that header (local runs,
    other hosts) it is the connection's address as before."""
    for name in ("cf-connecting-ip", "true-client-ip"):
        value = (request.headers.get(name) or "").strip()
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            continue
    return request.client.host if request.client else ""


def _token(request: Request) -> str:
    h = request.headers.get("authorization") or ""
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return (request.headers.get("x-session-token") or "").strip()


def bind_actor(request: Request, user: User | None, name: str | None = None) -> activity.Actor:
    actor = activity.Actor(id=user.id if user else None, name=name or (user.name if user else "anonymous"),
                           role=user.role if user else None, ip=client_ip(request),
                           user_agent=(request.headers.get("user-agent") or "")[:255])
    activity.current.set(actor)
    request.state.actor = actor
    request.state.user = user
    return actor


async def _resolve(request: Request, db: AsyncSession) -> User | None:
    """The signed-in person, a bootstrap pseudo-owner (admin key, no accounts yet), or 401."""
    token = _token(request)
    if token:
        user = await auth.session_user(db, token)
        if user is None:
            bind_actor(request, None)
            raise HTTPException(401, "Your session has ended. Please sign in again.")
        bind_actor(request, user)
        return user
    key = (request.headers.get("x-admin-key") or "").strip()
    if key:
        if await has_users(db):
            bind_actor(request, None)
            raise HTTPException(401, "Sign in with your own account. The admin key only works until the owner "
                                     "account has been created.")
        if hmac.compare_digest(key, get_settings().admin_key):
            bind_actor(request, None, name="admin key (setup)").role = "owner"
            return None
    bind_actor(request, None)
    raise HTTPException(401, "Please sign in.")


async def require_admin(request: Request, db: AsyncSession = Depends(get_db)) -> User | None:
    user = await _resolve(request, db)
    if user is not None and not auth.is_admin(user):
        raise HTTPException(403, "This page is for admins. Your account only has the Employee inbox.")
    return user


async def require_owner(request: Request, db: AsyncSession = Depends(get_db)) -> User | None:
    user = await _resolve(request, db)
    if user is not None and user.role != "owner":
        raise HTTPException(403, "Only the owner can do this.")
    return user


async def require_staff(request: Request, db: AsyncSession = Depends(get_db)) -> User | None:
    return await _resolve(request, db)


def stepup_required(action: str) -> HTTPException:
    """428 with the action's name, so the dashboard can ask for the password and code and retry."""
    return HTTPException(428, {"stepup": action, "message": f"Confirm with your password and a one-time code to "
                                                           f"{auth.STEPUP_ACTIONS[action]}."})


def require_stepup(action: str):
    """Dependency factory: the request must carry an approval (X-Stepup-Token) for exactly `action`,
    obtained with the password and a fresh one-time code. While no account exists yet (setup with the
    admin key) there is nobody to confirm with, so it is not asked for."""

    async def dep(request: Request, user: User | None = Depends(require_admin),
                  x_stepup_token: str | None = Header(default=None)) -> User | None:
        if user is None:  # setup admin key: no accounts exist yet, so there is nobody to confirm with
            return None
        if not auth.use_stepup(x_stepup_token or "", user.id, action):
            raise stepup_required(action)
        return user

    return dep
