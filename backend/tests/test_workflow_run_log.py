"""Every workflow run that ends leaves a line with its start, end and reason, for the dashboard."""
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.db import session_scope
from app.models import WorkflowRunLog
from app.services import handover
from app.services.workflow import history
from tests.flow import SHREE, send, tap
from tests.test_main_workflow import main  # noqa: F401 - the fixture
from tests.test_workflow_runtime import _clean, run_of  # noqa: F401 - _clean is an autouse fixture


async def _lines():
    async with session_scope() as db:
        return list((await db.execute(select(WorkflowRunLog).where(WorkflowRunLog.phone_e164 == SHREE)
                                      .order_by(WorkflowRunLog.id))).scalars())


async def test_a_finished_run_is_logged_once_with_its_times(main):
    async with session_scope() as db:
        await db.execute(delete(WorkflowRunLog))
    await send(SHREE, "hi")
    await tap(SHREE, "English")
    await send(SHREE, "bye")
    assert (await run_of(SHREE)).status == "done"
    lines = await _lines()
    assert len(lines) == 1
    line = lines[0]
    assert line.workflow_key == main["main"] and line.outcome == "said goodbye"
    assert line.started_at is not None and line.finished_at >= line.started_at

    stats = await history.stats(7)
    assert stats[main["main"]]["runs"] == 1 and stats[main["main"]]["avg_seconds"] is not None


async def test_a_hand_over_to_a_person_ends_and_logs_the_run(main):
    async with session_scope() as db:
        await db.execute(delete(WorkflowRunLog))
    await send(SHREE, "hi")
    async with session_scope() as db:
        await handover.start(db, SHREE, "Asha", source="test")
    assert (await run_of(SHREE)).status == "done"
    assert [x.outcome for x in await _lines()] == ["handed to a person"]


async def test_the_stats_endpoint_answers():
    from app.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/admin/api/workflows/stats?days=7", headers={"X-Admin-Key": "test-admin"})
    assert r.status_code == 200 and "workflows" in r.json()
