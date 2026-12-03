"""Your team: the people a chat can be handed to, and who has which chat.

Kept here rather than in `handover.py` because the two answer different questions - handover says
*whether* a person has the chat, this says *who*. A later team dashboard reads the same two
functions; nothing about this list is specific to Live sessions.

WATI has no API that lists operators or teams, so the list is yours to keep: a name for the
dashboard, plus the WATI login email (one person) or the WATI team name (a team) that says where the
chat should land in WATI. A member with neither is still useful - the chat is recorded as theirs
here - but WATI is not told, so nothing appears in anyone's WATI inbox.
"""
from __future__ import annotations

import re

import structlog
from sqlalchemy import func, select

from ..models import AgentHandover, TeamMember, utcnow

log = structlog.get_logger(__name__)

NAME_MAX = 120
EMAIL_MAX = 255
NOTE_MAX = 255
_EMAIL = re.compile(r"^[^@\s]+@[^@\s.]+\.[^@\s]+$")


class TeamError(ValueError):
    """Something the owner typed that cannot be saved, in words they can act on."""


def clean(values: dict) -> dict:
    """Check one member's details. Raises TeamError with a sentence, never a field code."""
    name = " ".join(str(values.get("name") or "").split())[:NAME_MAX]
    email = str(values.get("wati_email") or "").strip()[:EMAIL_MAX]
    wati_team = " ".join(str(values.get("wati_team") or "").split())[:NAME_MAX]
    note = " ".join(str(values.get("note") or "").split())[:NOTE_MAX]
    if not name:
        raise TeamError("Give this person or team a name - it is what you will see when assigning a chat.")
    if email and wati_team:
        raise TeamError("Choose one: a WATI login email hands the chat to one person, a WATI team name hands it "
                        "to a whole team. Fill in the other one only.")
    if email and not _EMAIL.match(email):
        raise TeamError(f"“{email}” is not an email address. Use the address that person signs in to WATI with.")
    return {"name": name, "wati_email": email or None, "wati_team": wati_team or None,
            "note": note or None, "active": bool(values.get("active", True))}


def target_of(m: TeamMember | None) -> tuple[str, str]:
    """(kind, value) for WATI: ("operator", email) | ("team", name) | ("", "") when WATI is not told."""
    if m is None:
        return "", ""
    if m.wati_email:
        return "operator", m.wati_email
    if m.wati_team:
        return "team", m.wati_team
    return "", ""


def to_dict(m: TeamMember, chats: int = 0) -> dict:
    kind, value = target_of(m)
    return {"id": m.id, "name": m.name, "wati_email": m.wati_email or "", "wati_team": m.wati_team or "",
            "note": m.note or "", "active": bool(m.active), "wati_kind": kind, "wati_target": value,
            "chats": chats}


# ---------------- the list ----------------
async def members(db, *, only_active: bool = False) -> list[TeamMember]:
    stmt = select(TeamMember).order_by(TeamMember.active.desc(), TeamMember.name)
    if only_active:
        stmt = select(TeamMember).where(TeamMember.active.is_(True)).order_by(TeamMember.name)
    return list((await db.execute(stmt)).scalars())


async def listing(db) -> list[dict]:
    """The team with the number of chats each one has open right now, for the dashboard."""
    counts = dict((await db.execute(
        select(AgentHandover.assignee_id, func.count())
        .where(AgentHandover.active.is_(True), AgentHandover.assignee_id.is_not(None))
        .group_by(AgentHandover.assignee_id))).all())
    return [to_dict(m, counts.get(m.id, 0)) for m in await members(db)]


async def get(db, member_id: int | None) -> TeamMember | None:
    return await db.get(TeamMember, member_id) if member_id else None


async def find(db, *, email: str = "", wati_team: str = "") -> TeamMember | None:
    """The member a workflow's Assign step points at, so a chat assigned by a workflow shows a name
    rather than a raw email. Matching ignores case, as WATI does."""
    email, wati_team = email.strip().casefold(), " ".join(wati_team.split()).casefold()
    if not email and not wati_team:
        return None
    for m in await members(db):
        if email and (m.wati_email or "").strip().casefold() == email:
            return m
        if wati_team and " ".join((m.wati_team or "").split()).casefold() == wati_team:
            return m
    return None


async def save(db, member_id: int | None, values: dict) -> TeamMember:
    fields = clean(values)
    row = await get(db, member_id)
    if member_id and row is None:
        raise TeamError("That person is no longer on the list - the page may be out of date. Refresh and try again.")
    for other in await members(db):
        if other.id != member_id and other.name.casefold() == fields["name"].casefold():
            raise TeamError(f"There is already someone called “{other.name}”. Use a name you can tell apart, "
                            "otherwise you cannot tell who has which chat.")
    if row is None:
        row = TeamMember(created_at=utcnow())
        db.add(row)
    for k, v in fields.items():
        setattr(row, k, v)
    await db.flush()
    log.info("team_member_saved", id=row.id, name=row.name)
    return row


async def remove(db, member_id: int) -> bool:
    """Take someone off the list. Chats they have keep their name - who dealt with a customer is not
    something to rewrite - but nothing new can be assigned to them."""
    row = await get(db, member_id)
    if row is None:
        return False
    await db.execute(
        AgentHandover.__table__.update().where(AgentHandover.assignee_id == member_id).values(assignee_id=None))
    await db.delete(row)
    log.info("team_member_removed", id=member_id, name=row.name)
    return True
