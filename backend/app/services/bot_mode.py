"""The bot switches: LIVE (customers get replies) or OFFLINE (only test numbers do).

Two switches, each Live or Offline:
  * "bot"       - the order-status bot (its menu, order lookups, its replies)
  * "workflows" - the Workflow bot: every workflow, the main one included
Both Offline is the old master switch's Offline. "mode" is Live while either is Live.

Offline is enforced in one place - the WATI client refuses to send to any number that is not a test
number - so no path (the order-status bot, a workflow, a Wait timer, a retry) can reach a customer by
accident. Some messages are exempt, because a person or the system chose them deliberately:
  * system messages: an admin's sign-in code
  * a reply your employee types in the inbox
  * an order update of the Pouchwale Mini shop, which has its own switch
  * the one "our team will reply" note a customer gets while the bot is Offline (Settings)

Changing the switch needs the password and a one-time code (auth.STEPUP_ACTIONS), is written to the
activity log, and is emailed to everyone on the "bot_mode" alert list.

Test numbers are the ones in Settings -> Conversation -> Test numbers (the same list that reaches a
published workflow before everyone does).
"""
from __future__ import annotations

import contextvars
import json
import re
from contextlib import contextmanager

import structlog
from sqlalchemy import select

from ..config import get_settings
from ..db import session_scope
from ..models import AppSetting, utcnow

log = structlog.get_logger(__name__)

KEY = "bot_mode"
MODES = ("live", "offline")
TARGETS = ("all", "bot", "workflows")
# An upgraded server keeps doing what it did before: Live. Going Offline is then a deliberate act.
_state: dict = {"mode": "live", "bot": "live", "workflows": "live",
                "changed_at": None, "changed_by": None, "reason": None}
_exempt: contextvars.ContextVar[str | None] = contextvars.ContextVar("bot_mode_exempt", default=None)


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def test_numbers() -> frozenset[str]:
    raw = get_settings().workflow_test_numbers or ""
    return frozenset(d for d in (_digits(x) for x in re.split(r"[,;\n]+", raw)) if len(d) >= 8)


def is_test_number(phone: str) -> bool:
    return _digits(phone) in test_numbers()


def mode() -> str:
    return _state["mode"]


def is_live() -> bool:
    return _state["mode"] == "live"


def bot_live() -> bool:
    """The order-status bot answers customers (Offline overall switches it off too)."""
    return is_live() and _state.get("bot", "live") == "live"


def workflows_live() -> bool:
    """The Workflow bot answers customers."""
    return is_live() and _state.get("workflows", "live") == "live"


def bot_answers(phone: str) -> bool:
    return bot_live() or is_test_number(phone)


def workflows_answer(phone: str) -> bool:
    return workflows_live() or is_test_number(phone)


def state() -> dict:
    return {**_state, "bot": "live" if bot_live() else "offline",
            "workflows": "live" if workflows_live() else "offline", "test_numbers": sorted(test_numbers())}


@contextmanager
def system_message():
    """An admin's sign-in code: goes out whatever the switch says."""
    tok = _exempt.set("system")
    try:
        yield
    finally:
        _exempt.reset(tok)


@contextmanager
def human_message():
    """A reply an employee typed: a person decided to send it."""
    tok = _exempt.set("human")
    try:
        yield
    finally:
        _exempt.reset(tok)


@contextmanager
def offline_notice():
    """The short note that tells a customer the bot is away (processor.py sends it once a window)."""
    tok = _exempt.set("notice")
    try:
        yield
    finally:
        _exempt.reset(tok)


@contextmanager
def shop_message():
    """An order update of the Pouchwale Mini shop, which has its own on/off switch (shop_messages.py)."""
    tok = _exempt.set("shop")
    try:
        yield
    finally:
        _exempt.reset(tok)


def may_send(phone: str) -> bool:
    return is_live() or is_test_number(phone) or _exempt.get() is not None


def may_answer(phone: str) -> bool:
    """Should the bot process a customer's message at all? Offline: only test numbers."""
    return is_live() or is_test_number(phone)


async def load() -> None:
    try:
        async with session_scope() as db:
            row = await db.get(AppSetting, KEY)
        if row is not None:
            saved = json.loads(row.value)
            if saved.get("mode") in MODES:
                # saved before there were two switches: both follow the one it had
                saved.setdefault("bot", saved["mode"])
                saved.setdefault("workflows", saved["mode"])
                _state.update({k: v for k, v in saved.items() if k in _state})
    except Exception as e:  # noqa: BLE001 - a broken row must not stop the server; Live is the old behaviour
        log.warning("bot_mode_load_failed", error=str(e))
    log.info("bot_mode_loaded", mode=_state["mode"])


async def set_mode(new: str, by: str, reason: str = "", target: str = "all") -> dict:
    if new not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    if target not in TARGETS:
        raise ValueError(f"target must be one of {TARGETS}")
    if target == "all":
        _state.update({"bot": new, "workflows": new})
    else:
        if _state["mode"] == "offline":  # coming back from all-Offline: the other one stays off
            _state.update({"bot": "offline", "workflows": "offline"})
        _state[target] = new
    # Live while either switch is: WATI may then send, and the processor decides who answers
    _state["mode"] = "live" if "live" in (_state["bot"], _state["workflows"]) else "offline"
    _state.update({"changed_at": utcnow().isoformat(), "changed_by": by, "reason": reason[:200] or None})
    payload = json.dumps({k: _state[k] for k in ("mode", "bot", "workflows", "changed_at", "changed_by", "reason")})
    async with session_scope() as db:
        row = await db.get(AppSetting, KEY)
        if row is None:
            db.add(AppSetting(key=KEY, value=payload, is_secret=False))
        else:
            row.value = payload
    log.warning("bot_mode_changed", target=target, mode=new, bot=_state["bot"], workflows=_state["workflows"], by=by)
    return state()


def _reset_for_tests() -> None:
    _state.update({"mode": "live", "bot": "live", "workflows": "live", "changed_at": None, "changed_by": None,
                   "reason": None})
