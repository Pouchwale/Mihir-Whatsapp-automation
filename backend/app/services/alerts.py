"""Operational alerts: always the structured log and the dashboard; email to the addresses that chose
the alert's topic (System -> Alert emails); Slack too when a webhook is set."""
from __future__ import annotations

import time
from collections import deque
from datetime import datetime, timezone

import httpx
import structlog

from ..config import get_settings

log = structlog.get_logger(__name__)

recent: deque[dict] = deque(maxlen=100)
_last_sent: dict[str, float] = {}


async def notify(title: str, detail: str = "", level: str = "error", topic: str | None = "system") -> None:
    """`topic` decides who is emailed (see mailer.TOPIC_LABELS); None = dashboard and log only."""
    item = {"title": title, "detail": detail[:2000], "level": level, "topic": topic,
            "at": datetime.now(timezone.utc).isoformat()}
    recent.append(item)
    log.log(40 if level == "error" else 30, "alert", title=title, detail=detail[:500], topic=topic)
    if topic:
        from . import mailer  # lazy: mailer needs the database, alerts must import without it

        mailer.notify_topic_soon(topic, title, detail, level)
    url = get_settings().alert_slack_webhook
    if not url:
        return
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(url, json={"text": f"[{level.upper()}] {title}\n{detail[:1500]}"})
    except Exception as e:  # noqa: BLE001
        log.warning("alert_delivery_failed", error=str(e))


async def notify_throttled(key: str, title: str, detail: str = "", level: str = "error", min_interval_s: int = 300,
                           topic: str | None = "system") -> bool:
    """At most one alert per `key` per interval. An outage sends one message per customer otherwise,
    which buries the alert it is trying to raise. Returns True when the alert was actually sent."""
    now = time.monotonic()
    last = _last_sent.get(key)
    if last is not None and now - last < min_interval_s:
        return False
    _last_sent[key] = now
    await notify(title, detail, level, topic=topic)
    return True


def reset_throttle() -> None:
    """Tests only: forget when each key last fired."""
    _last_sent.clear()
