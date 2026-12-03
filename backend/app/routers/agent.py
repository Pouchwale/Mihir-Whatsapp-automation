"""The Employee inbox: chats a workflow (or an admin) handed to a person, answered from this site.

An agent sees the chats given to them plus the ones waiting for anybody; owners and admins see all.
Replies go to the customer through WATI and are written to the chat log and the activity log. The bot
stays quiet for a chat while a person has it, until it is handed back.

WhatsApp only allows a free reply within 24 hours of the customer's last message; after that only a
Meta-approved template can be sent, so the inbox says so instead of letting the send fail.
"""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import AgentHandover, Customer, MessageLog, TeamMember, User, utcnow
from ..security import require_staff
from ..services import activity, alerts, auth, bot_mode, handover, menus, team
from ..services.wati import wati

router = APIRouter(prefix="/agent/api")
WINDOW = timedelta(hours=24)


def _mine(user: User | None, row: dict) -> bool:
    if user is None or auth.is_admin(user):
        return True
    return row["assignee_id"] in (None, user.team_member_id)


async def _guard(db, user: User | None, phone: str) -> AgentHandover:
    row = await handover.active(db, phone)
    if row is None:
        raise HTTPException(404, "This chat is back with the bot (or was never handed over).")
    if user is not None and not auth.is_admin(user) and row.assignee_id not in (None, user.team_member_id):
        raise HTTPException(403, "This chat belongs to someone else.")
    return row


async def _last_inbound(db, phone: str):
    return await db.scalar(select(func.max(MessageLog.created_at)).where(MessageLog.phone_e164 == phone,
                                                                         MessageLog.direction == "in"))


@router.get("/inbox")
async def inbox(user: User | None = Depends(require_staff), db: AsyncSession = Depends(get_db)):
    rows = [r for r in await handover.list_active(db) if _mine(user, r)]
    for r in rows:
        last_in = await _last_inbound(db, r["phone"])
        r["last_inbound_at"] = last_in.isoformat() if last_in else None
        r["window_open"] = bool(last_in and utcnow() - last_in < WINDOW)
        r["mine"] = user is not None and r["assignee_id"] == user.team_member_id
    return {"me": auth.to_dict(user) if user else None, "chats": rows, "bot_mode": bot_mode.mode()}


@router.get("/inbox/{phone}")
async def chat(phone: str, user: User | None = Depends(require_staff), db: AsyncSession = Depends(get_db)):
    row = await _guard(db, user, phone)
    c = await db.get(Customer, phone)
    msgs = (await db.execute(select(MessageLog).where(MessageLog.phone_e164 == phone)
                             .order_by(desc(MessageLog.id)).limit(100))).scalars().all()
    last_in = await _last_inbound(db, phone)
    member = await db.get(TeamMember, row.assignee_id) if row.assignee_id else None
    return {"phone": phone, "customer": {"name": c.customer_name, "code": c.customer_code} if c else None,
            "assignee": row.assignee, "assignee_id": row.assignee_id, "assignee_name": member.name if member else None,
            "source": row.source, "started_at": row.started_at.isoformat() if row.started_at else None,
            "window_open": bool(last_in and utcnow() - last_in < WINDOW),
            "window_closes_at": (last_in + WINDOW).isoformat() if last_in else None,
            "messages": [{"id": m.id, "direction": m.direction, "type": m.msg_type, "text": m.text,
                          "outcome": m.outcome, "at": m.created_at.isoformat()} for m in reversed(msgs)]}


class ReplyIn(BaseModel):
    text: str


@router.post("/inbox/{phone}/reply")
async def reply(phone: str, body: ReplyIn, user: User | None = Depends(require_staff), db: AsyncSession = Depends(get_db)):
    await _guard(db, user, phone)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(400, "Write something to send.")
    if len(text) > menus.BODY_MAX:
        raise HTTPException(400, f"WhatsApp allows {menus.BODY_MAX} characters in one message; that one is {len(text)}.")
    last_in = await _last_inbound(db, phone)
    if not last_in or utcnow() - last_in >= WINDOW:
        raise HTTPException(409, "The customer last wrote more than 24 hours ago, so WhatsApp only allows an approved "
                                 "template now. Ask an admin to send one from WhatsApp templates.")
    try:
        with bot_mode.human_message():
            await wati.send_text(phone, text)
    except Exception as e:  # noqa: BLE001
        await activity.record("chat", "agent_reply_failed", target=phone, ok=False, detail={"error": str(e)[:300]})
        raise HTTPException(502, str(e).split(" -- ")[-1]) from None
    name = user.name if user else "admin"
    db.add(MessageLog(phone_e164=phone, direction="out", msg_type="text", text=text, outcome="agent",
                      step_after=f"agent:{name}"[:20]))
    row = await handover.active(db, phone)
    if row is not None and user is not None and row.assignee_id is None and user.team_member_id:
        await handover.reassign(db, phone, user.name, user.team_member_id)  # answering an open chat takes it
    await activity.record("chat", "agent_replied", target=phone, detail={"chars": len(text), "text": text[:500]})
    return {"ok": True}


@router.post("/inbox/{phone}/take")
async def take(phone: str, user: User | None = Depends(require_staff), db: AsyncSession = Depends(get_db)):
    await _guard(db, user, phone)
    if user is None or not user.team_member_id:
        raise HTTPException(400, "Your account is not on the team list, so chats cannot be given to you.")
    await handover.reassign(db, phone, user.name, user.team_member_id)
    await activity.record("chat", "chat_taken", target=phone)
    alerts.recent.append({"title": f"{user.name} took the chat with {phone}", "detail": "", "level": "info",
                          "topic": "staff", "at": utcnow().isoformat()})
    return {"ok": True}


class PassIn(BaseModel):
    member_id: int


@router.post("/inbox/{phone}/pass")
async def pass_on(phone: str, body: PassIn, user: User | None = Depends(require_staff), db: AsyncSession = Depends(get_db)):
    await _guard(db, user, phone)
    member = await team.get(db, body.member_id)
    if member is None or not member.active:
        raise HTTPException(404, "That person is not on the team list.")
    await handover.reassign(db, phone, member.name, member.id)
    who = user.name if user else "admin"
    await activity.record("chat", "chat_passed_on", target=phone, detail={"to": member.name})
    await alerts.notify(f"Chat passed on: {phone} -> {member.name}", f"By {who}.", level="info", topic="staff")
    return {"ok": True, "assignee": member.name}


@router.post("/inbox/{phone}/release")
async def hand_back(phone: str, user: User | None = Depends(require_staff), db: AsyncSession = Depends(get_db)):
    await _guard(db, user, phone)
    who = user.name if user else "admin"
    await handover.end(db, phone, f"handed back by {who}")
    await activity.record("chat", "chat_handed_back", target=phone)
    await alerts.notify(f"Chat handed back to the bot: {phone}", f"By {who}.", level="info", topic="staff")
    return {"ok": True}


@router.get("/team")
async def team_list(user: User | None = Depends(require_staff), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(TeamMember).where(TeamMember.active.is_(True)).order_by(TeamMember.name))).scalars().all()
    return [{"id": m.id, "name": m.name} for m in rows]
