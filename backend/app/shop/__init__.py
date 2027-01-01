"""The Pouchwale Mini shop: a module of its own beside the order-status bot.

  api.py        what the shop calls (/api/shop/..., with SHOP_API_KEY)
  messages.py   sends its messages through WATI and follows their delivery reports
  models.py     its table, shop_messages
  screen.py     its page in the dashboard (dashboard/src/shop)

The bot's own code knows this module only through the functions below, messages.take_report (webhook) and
the table (clean-up of old rows). With SHOP_API_KEY empty the shop's addresses are closed.
"""
from __future__ import annotations

MIN_KEY = 32


def install(app) -> None:
    from . import api, screen

    app.include_router(api.router)
    app.include_router(screen.router)


def schedule(scheduler) -> None:
    from apscheduler.triggers.interval import IntervalTrigger

    from . import messages

    scheduler.add_job(messages.run, IntervalTrigger(seconds=5), id="shop_messages", replace_existing=True,
                      max_instances=1, coalesce=True)


def problems(s) -> list[str]:
    """What must stop a production start."""
    if s.shop_api_key and len(s.shop_api_key.strip()) < MIN_KEY:
        return [f"SHOP_API_KEY is shorter than {MIN_KEY} characters - whoever guesses it can send the shop's "
                "WhatsApp templates. Set a long random value, or leave it empty to close the shop connection."]
    return []


def webhook_events(s) -> tuple[str, ...]:
    """The delivery reports the shop needs from WATI, over the bot's own webhook."""
    from . import messages

    return tuple(messages.REPORTS) if s.shop_api_key else ()
