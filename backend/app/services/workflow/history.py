"""Ending a workflow run, and keeping a line about it for the dashboard's timings.

Every place a run ends goes through `close`, so a run is never marked done without its line in
`workflow_run_log`. The line joins the run's own database session; nothing is written separately.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import object_session

from ...models import WorkflowRun, WorkflowRunLog, utcnow


def close(run: WorkflowRun, why: str, at: datetime | None = None) -> None:
    if run.status == "done":
        return  # already ended, and already logged
    end = at or utcnow()
    run.status, run.due_at = "done", None
    run.last_key, run.last_finished_at = run.workflow_key, end
    db = object_session(run)
    if db is not None:
        db.add(WorkflowRunLog(phone_e164=run.phone_e164, workflow_key=run.workflow_key, version=run.version,
                              trigger=(run.trigger or "")[:80] or None, started_at=run.started_at,
                              finished_at=end, outcome=(why or "")[:120] or None))


async def stats(days: int) -> dict[str, dict]:
    """Per workflow, the runs that ended in the last `days` days: how many, how long they took, and
    how they ended. Only runs ended since this log began are counted."""
    from datetime import timedelta

    from sqlalchemy import select

    from ...db import session_scope

    since = utcnow() - timedelta(days=days)
    async with session_scope() as db:
        rows = (await db.execute(select(WorkflowRunLog.workflow_key, WorkflowRunLog.started_at, WorkflowRunLog.finished_at,
                                        WorkflowRunLog.outcome).where(WorkflowRunLog.finished_at >= since))).all()
    out: dict[str, dict] = {}
    for key, start, end, outcome in rows:
        s = out.setdefault(key, {"runs": 0, "timed": 0, "total_seconds": 0.0, "max_seconds": 0.0, "outcomes": {}})
        s["runs"] += 1
        s["outcomes"][outcome or "ended"] = s["outcomes"].get(outcome or "ended", 0) + 1
        if start and end and end >= start:
            took = (end - start).total_seconds()
            s["timed"] += 1
            s["total_seconds"] += took
            s["max_seconds"] = max(s["max_seconds"], took)
    for s in out.values():
        s["avg_seconds"] = round(s["total_seconds"] / s["timed"], 1) if s["timed"] else None
        s["max_seconds"] = round(s["max_seconds"], 1) if s["timed"] else None
        del s["total_seconds"], s["timed"]
    return out


async def log_began() -> str | None:
    """When the first run was logged, so the page can say the timings start there."""
    from sqlalchemy import func, select

    from ...db import session_scope

    async with session_scope() as db:
        first = await db.scalar(select(func.min(WorkflowRunLog.finished_at)))
    return first.isoformat() if first else None
