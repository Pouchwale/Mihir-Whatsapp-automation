"""The shop module's own table."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from ..models import utcnow


class ShopMessage(Base):
    """One WhatsApp message the Pouchwale Mini shop handed over (messages.py)."""

    __tablename__ = "shop_messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # the shop's own id: the same one is kept once
    phone_e164: Mapped[str] = mapped_column(String(15))
    template: Mapped[str] = mapped_column(String(120))
    language: Mapped[str | None] = mapped_column(String(20))
    params: Mapped[str] = mapped_column(Text, default="{}")  # JSON: variable -> value
    state: Mapped[str] = mapped_column(String(12), default="queued")  # queued|sending|sent|delivered|read|failed|skipped
    error: Mapped[str | None] = mapped_column(String(320))
    unsure: Mapped[bool] = mapped_column(Boolean, default=False)  # failed, but it may have gone out
    tries: Mapped[int] = mapped_column(Integer, default=0)
    next_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime)  # when the last try began
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    wati_msg_id: Mapped[str | None] = mapped_column(String(100), index=True)
    wati_local_id: Mapped[str | None] = mapped_column(String(100), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


Index("ix_shop_messages_due", ShopMessage.state, ShopMessage.next_at)
