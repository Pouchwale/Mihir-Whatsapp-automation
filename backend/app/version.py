"""The release this server runs, shown in the dashboard footer, Settings -> About and /health.

Bump VERSION and add a CHANGES entry with every release that goes to Render, then tag the commit
(git tag v2.0.0). The newest release is first.
"""
from __future__ import annotations

import os

VERSION = "2.0.0"
RELEASED = "2026-12-03"

CHANGES: list[dict] = [
    {
        "version": "2.0.0",
        "date": "2026-12-03",
        "items": [
            "Every person signs in with their own account: owners and admins with phone number, password and a "
            "one-time code; employees with their user ID and password.",
            "Employee inbox: chats handed over by a workflow are answered from this site.",
            "Activity log of every action (who, when, from where, what changed), tamper-evident, exportable as "
            "JSON or CSV.",
            "Alert emails to as many addresses as you like, each choosing which alerts it gets.",
            "Failed order / customer imports email at once and retry automatically (1, 3, 5 minutes).",
            "Live WhatsApp (WATI) connection status on every page, with history and emails when it goes down.",
            "Bot Live / Offline switch with test numbers; changing it needs password and a one-time code.",
            "Daily backup of the whole database and every imported file to Google Drive, with restore.",
            "Security: account lockout, new-device alerts, security headers, the /admin file-read hole closed.",
            "Dropbox share links missing ?rlkey= are explained instead of failing with 'Expected BOF record'.",
            "PouchWale look for the whole dashboard.",
        ],
    },
]


def build() -> dict:
    """What is running: the release, plus the exact commit when the host tells us (Render does)."""
    commit = os.environ.get("RENDER_GIT_COMMIT") or os.environ.get("GIT_COMMIT") or ""
    return {"version": VERSION, "released": RELEASED, "commit": commit[:12] or None,
            "branch": os.environ.get("RENDER_GIT_BRANCH") or None,
            "service": os.environ.get("RENDER_SERVICE_NAME") or None}
