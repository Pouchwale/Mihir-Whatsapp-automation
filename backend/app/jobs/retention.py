"""Nightly clean-up: records that would otherwise grow forever.

How long each kind is kept comes from the settings (KEEP_*_DAYS in .env; 0 = keep forever):
  chat log 180 days (phone numbers and message text; the dashboard's reports look back 90),
  handled queue items 30, dashboard activity 365, refresh history 30, settled order updates 180.
Sign-in records are only needed until they expire, so those stay fixed.

Refresh history is the big one: one row of several KB per order refresh, every 5 minutes, ~400 MB a
year if nothing removed it. The newest run of each kind is always kept, so the dashboard still shows
when the last refresh / backup happened. Order updates still waiting for a person or the daily send
are never removed, whatever their age."""
from __future__ import annotations

from datetime import timedelta

import structlog
from sqlalchemy import delete, func, select

from ..config import get_settings
from ..db import session_scope
from ..models import ActivityLog, AuthSession, InboundQueue, MessageLog, OrderUpdate, OtpChallenge, SyncRun, utcnow
from ..shop.models import ShopMessage

log = structlog.get_logger(__name__)

FIXED_DAYS = {"sign_ins": 7, "codes": 1}
WAITING_UPDATES = ("held", "queued")  # services/auto_updates.WAITING


def keep_days() -> dict[str, int]:
    s = get_settings()
    return {"messages": s.keep_chat_days, "shop_messages": s.keep_chat_days, "queue": s.keep_queue_days, "activity": s.keep_activity_days,
            "sync_history": s.keep_sync_history_days, "order_updates": s.keep_order_updates_days, **FIXED_DAYS}


async def run() -> dict[str, int]:
    now = utcnow()
    days = keep_days()
    gone: dict[str, int] = {}
    async with session_scope() as db:
        # looked up first: MySQL refuses a DELETE that reads its own table in a subquery
        newest_per_kind = [i for i in (await db.execute(select(func.max(SyncRun.id)).group_by(SyncRun.kind))).scalars() if i]
        for name, stmt in (
            ("messages", lambda cut: delete(MessageLog).where(MessageLog.created_at < cut)),
            ("shop_messages", lambda cut: delete(ShopMessage).where(ShopMessage.created_at < cut,
                                                                    ShopMessage.state.not_in(("queued", "sending")))),
            ("queue", lambda cut: delete(InboundQueue).where(InboundQueue.status.in_(("done", "failed")),
                                                             InboundQueue.created_at < cut)),
            ("activity", lambda cut: delete(ActivityLog).where(ActivityLog.at < cut)),
            ("sync_history", lambda cut: delete(SyncRun).where(SyncRun.started_at < cut,
                                                               SyncRun.id.not_in(newest_per_kind))),
            ("order_updates", lambda cut: delete(OrderUpdate).where(OrderUpdate.created_at < cut,
                                                                    OrderUpdate.status.not_in(WAITING_UPDATES))),
            ("sign_ins", lambda cut: delete(AuthSession).where(AuthSession.expires_at < cut)),
            ("codes", lambda cut: delete(OtpChallenge).where(OtpChallenge.expires_at < cut)),
        ):
            keep = days[name]
            if not keep or keep <= 0:
                continue  # 0 = keep forever
            gone[name] = (await db.execute(stmt(now - timedelta(days=keep)), execution_options={"synchronize_session": False})).rowcount or 0
    log.info("retention_cleanup", **gone)
    return gone
