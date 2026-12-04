"""The Subagents view of a conversation (tui.subagents) and its sidebar button."""
from datetime import UTC, datetime, timedelta

import pytest
from textual.widgets import DataTable

from ccc import subagent_runs
from ccc.storage import Storage
from ccc.subagent_runs import Run, Step
from ccc.tui.app import CCContinueApp
from ccc.tui.subagents import SubagentsPanel

START = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _offline(monkeypatch, tmp_path):
    monkeypatch.setattr("ccc.tui.session_picker.discover_sessions", lambda: [])
    monkeypatch.setattr("ccc.tui.analytics.get_pro_usage", lambda: None)
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path / "projects")


def _runs() -> list[Run]:
    """Two runs of the conversation; the second one's first step started a nested one."""
    def run(run_id, parent, offset, **kw):
        return Run(id=run_id, parent_id=parent, kind="Explore", description=run_id, status=subagent_runs.DONE,
                   started=START + timedelta(seconds=offset), duration_ms=5000, **kw)

    step = Step(index=0, tool="Agent", arg="look", started=START + timedelta(seconds=11), offset_ms=1000,
                duration_ms=2000, agent_id="nested")
    return [run("first", "", 0), run("second", "", 10, steps=[step]), run("nested", "second", 11, depth=2)]


async def _open_panel(pilot, app) -> SubagentsPanel:
    await pilot.pause()
    await pilot.press("c")
    await pilot.pause()
    await pilot.click("#sidebar-subagents")
    await pilot.pause()
    return app.screen.query_one(SubagentsPanel)


@pytest.mark.asyncio
async def test_the_subagents_button_opens_the_view(tmp_path, monkeypatch):
    # The action is async: the button used to call it without awaiting, so nothing happened.
    monkeypatch.setattr(subagent_runs, "read_runs", lambda session_id: _runs())
    db_path = tmp_path / "history.db"
    Storage(db_path).create_queue("shop", str(tmp_path), "s1")
    app = CCContinueApp(str(db_path))
    async with app.run_test(size=(160, 45)) as pilot:
        panel = await _open_panel(pilot, app)
        assert app.screen.has_class("-subagents-open")
        assert panel.query_one("#sa-table", DataTable).row_count == 4  # the conversation + three runs
        await pilot.click("#sidebar-subagents")
        await pilot.pause()
        assert not app.screen.query(SubagentsPanel)


@pytest.mark.asyncio
async def test_enter_on_a_step_goes_to_the_run_it_started(tmp_path, monkeypatch):
    # Row 0 of the table is the conversation itself: the cursor landed one row above the nested run.
    monkeypatch.setattr(subagent_runs, "read_runs", lambda session_id: _runs())
    db_path = tmp_path / "history.db"
    Storage(db_path).create_queue("shop", str(tmp_path), "s1")
    app = CCContinueApp(str(db_path))
    async with app.run_test(size=(160, 45)) as pilot:
        panel = await _open_panel(pilot, app)
        table = panel.query_one("#sa-table", DataTable)
        table.move_cursor(row=table.get_row_index("second"))
        await pilot.pause()
        assert panel.selected == "second"
        await pilot.press("tab")  # Prompt → Steps
        await pilot.pause()
        assert panel.tab == "steps"
        await pilot.press("enter")
        await pilot.pause()
        assert panel.selected == "nested"
        assert table.cursor_row == table.get_row_index("nested")
        assert table.has_focus
