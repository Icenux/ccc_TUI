"""The right mouse button (#414): a menu at the pointer with the keys of what is under it."""
import pytest
from textual.widgets import DataTable, OptionList

from ccc import pipelines
from ccc.storage import Storage
from ccc.tui.app import CCContinueApp
from ccc.tui.context_menu import ContextMenu, items
from ccc.tui.workflows_page import RunInputsModal, WorkflowsScreen


@pytest.fixture(autouse=True)
def _offline(monkeypatch, tmp_path):
    monkeypatch.setattr("ccc.tui.session_picker.discover_sessions", lambda: [])
    monkeypatch.setattr("ccc.tui.analytics.get_pro_usage", lambda: None)
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path / "projects")
    monkeypatch.setenv("CCC_SECRETS_FILE", str(tmp_path / "secrets.json"))


def _flow(name, title):
    return {"name": name, "title": title, "inputs": {"who": {"default": "me"}},
            "nodes": [{"id": "a", "type": "shell", "command": "echo {{input.who}}"}]}


def _app(tmp_path):
    storage = Storage(tmp_path / "history.db")
    for name, title in (("alpha", "Alpha"), ("beta", "Beta"), ("gamma", "Gamma")):
        pipelines.save(storage, _flow(name, title))
    return CCContinueApp(str(tmp_path / "history.db")), storage


async def _right_click(app, pilot, widget=None, offset=(0, 0)):
    """As the terminal sends it (through App.on_event — the pilot's clicks skip that)."""
    from textual import events

    x, y = (widget.region.x + offset[0], widget.region.y + offset[1]) if widget is not None else offset
    for kind in (events.MouseDown, events.MouseUp):
        app.post_message(kind(None, x, y, 0, 0, 3, False, False, False, screen_x=x, screen_y=y))
        await pilot.pause()
    await pilot.pause()


async def _workflows(app, pilot):
    await pilot.pause()
    await pilot.press("W")
    await pilot.pause()
    assert isinstance(app.screen, WorkflowsScreen)
    return app.screen.query_one("#workflows-table", DataTable)


@pytest.mark.asyncio
async def test_the_menu_lists_the_keys_of_the_row_under_the_pointer(tmp_path):
    app, _storage = _app(tmp_path)
    async with app.run_test(size=(150, 50)) as pilot:
        table = await _workflows(app, pilot)
        assert table.cursor_row == 0
        await _right_click(app, pilot, table, (3, 3))  # the third row (a header row above)
        await pilot.pause()
        assert table.cursor_row == 2  # selected first, not opened
        assert isinstance(app.screen, ContextMenu)
        labels = [(e.label, e.key) for e in app.screen.entries]
        assert ("Run the workflow", "r") in labels and ("Edit the workflow", "e") in labels
        assert not any(e.action.startswith("switch") or e.key == "W" for e in app.screen.entries)
        shown = [e.shown for e in app.screen.entries]
        assert shown == sorted(shown, reverse=True)  # the key strip's keys first


@pytest.mark.asyncio
async def test_choosing_an_item_does_what_its_key_does(tmp_path):
    app, _storage = _app(tmp_path)
    async with app.run_test(size=(150, 50)) as pilot:
        table = await _workflows(app, pilot)
        await _right_click(app, pilot, table, (3, 2))
        await pilot.pause()
        menu = app.screen
        index = next(i for i, e in enumerate(menu.entries) if e.label == "Run the workflow")
        menu.query_one(OptionList).highlighted = index
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, RunInputsModal)  # r on beta: asks for its inputs


@pytest.mark.asyncio
async def test_escape_a_click_beside_or_the_items_key(tmp_path):
    app, _storage = _app(tmp_path)
    async with app.run_test(size=(150, 50)) as pilot:
        table = await _workflows(app, pilot)
        await _right_click(app, pilot, table, (3, 1))
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(app.screen, WorkflowsScreen)
        await _right_click(app, pilot, table, (3, 1))
        await pilot.pause()
        await pilot.click(offset=(1, 48))
        await pilot.pause()
        assert isinstance(app.screen, WorkflowsScreen)
        await _right_click(app, pilot, table, (3, 1))
        await pilot.pause()
        await pilot.press("r")
        await pilot.pause()
        assert isinstance(app.screen, RunInputsModal)


@pytest.mark.asyncio
async def test_the_menu_stays_inside_the_screen(tmp_path):
    app, _storage = _app(tmp_path)
    async with app.run_test(size=(150, 50)) as pilot:
        await _workflows(app, pilot)
        await _right_click(app, pilot, None, (148, 48))
        await pilot.pause()
        assert isinstance(app.screen, ContextMenu)
        box = app.screen.query_one("#context-menu").region
        assert box.right <= 150 and box.bottom <= 50 and box.width > 10


@pytest.mark.asyncio
async def test_a_left_click_still_opens_and_a_double_click_is_the_main_action(tmp_path):
    app, _storage = _app(tmp_path)
    async with app.run_test(size=(150, 50)) as pilot:
        table = await _workflows(app, pilot)
        await pilot.double_click(table, offset=(3, 2))
        await pilot.pause()
        assert app.screen.query_one("#workflows-runs", DataTable).has_focus  # Enter on a workflow: its runs


@pytest.mark.asyncio
async def test_a_user_key_shows_as_changed(tmp_path):
    from ccc import keymap

    app, storage = _app(tmp_path)
    keymap.save(storage, {**keymap.current(storage), "workflows.run": "R"})
    async with app.run_test(size=(150, 50)) as pilot:
        await _workflows(app, pilot)
        run = next((e for e in items(app) if e.label == "Run the workflow"), None)
        assert run is not None and run.raw == "R" and run.key == app.get_key_display(
            next(b for _n, b, _e, _t in app.screen.active_bindings.values() if b.id == "workflows.run"))


def test_the_word_under_the_pointer():
    from ccc.tui.context_menu import word_at

    line = "y / Enter yes  ·  n / Esc no"
    assert word_at(line, 0) == "y" and word_at(line, 6) == "Enter" and word_at(line, 22) == "Esc"
    assert word_at(line, 1) == "" and word_at(line, 99) == ""


@pytest.mark.asyncio
async def test_a_click_on_a_key_in_a_hint_presses_it(tmp_path):
    from ccc.tui.layout import ConfirmModal

    app, _storage = _app(tmp_path)
    answers = []
    async with app.run_test(size=(150, 50)) as pilot:
        await pilot.pause()
        for index in (0, 1):
            app.push_screen(ConfirmModal("Q", "Sure?"), answers.append)
            await pilot.pause()
            hint = app.screen.query_one(".confirm-hint")
            line = hint.render_line(0).text
            column = line.index("y") if index == 0 else line.index("Esc") + 1
            top = hint.content_region.y - hint.region.y  # the hint's top border
            await pilot.click(hint, offset=(column, top))
            await pilot.pause()
    assert answers == [True, False]
