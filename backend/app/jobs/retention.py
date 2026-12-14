"""Nightly clean-up: records that would otherwise grow forever.

The chat log holds phone numbers and message text, so it is kept only as long as the dashboard's
reports look back (90 days) with room to spare. Sign-in records are only needed until they expire."""
from __future__ import annotations

from datetime import timedelta

import structlog
from sqlalchemy import delete

from ..db import session_scope
from ..models import ActivityLog, AuthSession, InboundQueue, MessageLog, OtpChallenge, utcnow

log = structlog.get_logger(__name__)

KEEP_DAYS = {"messages": 180, "queue": 30, "activity": 365, "sign_ins": 7, "codes": 1}


async def run() -> dict[str, int]:
    now = utcnow()
    days = lambda k: now - timedelta(days=KEEP_DAYS[k])  # noqa: E731
    gone: dict[str, int] = {}
    async with session_scope() as db:
        for name, stmt in (
            ("messages", delete(MessageLog).where(MessageLog.created_at < days("messages"))),
            ("queue", delete(InboundQueue).where(InboundQueue.status.in_(("done", "failed")),
                                                 InboundQueue.created_at < days("queue"))),
            ("activity", delete(ActivityLog).where(ActivityLog.at < days("activity"))),
            ("sign_ins", delete(AuthSession).where(AuthSession.expires_at < days("sign_ins"))),
            ("codes", delete(OtpChallenge).where(OtpChallenge.expires_at < days("codes"))),
        ):
            gone[name] = (await db.execute(stmt)).rowcount or 0
    log.info("retention_cleanup", **gone)
    return gone
