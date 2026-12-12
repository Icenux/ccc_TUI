import pytest
from rich.text import Text
from textual.widgets import Button, Static

from ccc import updates
from ccc.tui.app import CCContinueApp
from ccc.tui.update import UpdateModal

STATE = updates.UpdateState(checked_at="2026-10-30T12:00:00", installed="0.1.0", version="0.2.0",
                            notes="Add rate limiting\n\nFix the login")


@pytest.fixture(autouse=True)
def _offline(monkeypatch, tmp_path):
    monkeypatch.setattr("ccc.tui.session_picker.discover_sessions", lambda: [])
    monkeypatch.setattr("ccc.tui.analytics.get_pro_usage", lambda: None)
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path / "projects")
    monkeypatch.setattr(updates, "refusal", lambda storage, *a: None)


def _app(tmp_path):
    return CCContinueApp(str(tmp_path / "history.db"))


async def _opened(app, pilot):
    """The window is up and knows whether it can update (asked in a thread)."""
    await pilot.pause()
    await app.workers.wait_for_complete()
    await pilot.pause()


@pytest.mark.asyncio
async def test_a_new_version_shows_a_line_and_the_key_opens_the_window(tmp_path):
    app = _app(tmp_path)
    updates.save(app.storage, STATE)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        line = app.screen.query_one("#update-state", Static)
        assert line.display and "0.2.0" in line.render().plain
        await pilot.press("U")
        await _opened(app, pilot)
        assert isinstance(app.screen, UpdateModal)
        info = app.screen.query_one("#update-info", Static).render().plain
        assert "ccc 0.2.0 is out (installed: 0.1.0)" in info
        assert "Add rate limiting" in info and "Fix the login" in info
        assert not app.screen.query_one("#update-apply", Button).disabled


@pytest.mark.asyncio
async def test_no_line_when_up_to_date_or_looking_is_off(tmp_path):
    app = _app(tmp_path)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        assert not app.screen.query_one("#update-state", Static).display
        updates.save(app.storage, STATE)
        app.storage.set_setting(updates.CHECK_KEY, "off")
        app.screen.refresh_daemon_state()
        assert not app.screen.query_one("#update-state", Static).display


@pytest.mark.asyncio
async def test_the_window_says_why_it_cant_update_and_applies_when_it_can(tmp_path, monkeypatch):
    app = _app(tmp_path)
    updates.save(app.storage, STATE)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        monkeypatch.setattr(updates, "refusal", lambda storage, *a: "A task is running (shop) — the restart would stop it.")
        await pilot.press("U")
        await _opened(app, pilot)
        assert "shop" in app.screen.query_one("#update-info", Static).render().plain
        assert app.screen.query_one("#update-apply", Button).disabled
        await pilot.press("escape")
        await pilot.pause()
        monkeypatch.setattr(updates, "refusal", lambda storage, *a: None)
        applied = []
        monkeypatch.setattr(updates, "apply", lambda storage: applied.append(1) or (True, "Installing ccc 0.2.0 — ccc restarts when that is done."))
        await pilot.press("U")
        await _opened(app, pilot)
        app.screen.query_one("#update-apply", Button).press()
        await pilot.pause(0.3)
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert applied == [1]
        assert "Installing ccc 0.2.0" in app.screen.query_one("#update-info", Static).render().plain


@pytest.mark.asyncio
async def test_check_again_looks_now(tmp_path, monkeypatch):
    app = _app(tmp_path)
    updates.save(app.storage, STATE)
    looked = []
    monkeypatch.setattr(updates, "check", lambda storage: looked.append(1) or updates.save(storage, updates.UpdateState(
        checked_at="2026-10-30T13:00:00")))
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("U")
        await _opened(app, pilot)
        app.screen.query_one("#update-check", Button).press()
        await pilot.pause(0.3)
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert looked == [1]
        assert "up to date" in app.screen.query_one("#update-info", Static).render().plain


@pytest.mark.asyncio
async def test_a_restart_line_under_the_daemon_state_restarts_when_clicked(tmp_path, monkeypatch):
    app = _app(tmp_path)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        line = app.screen.query_one("#restart-state", Static)
        assert not line.display
        monkeypatch.setattr(updates, "restart_needed", lambda storage: True)
        app.screen.refresh_daemon_state()
        assert line.display and "restart needed" in line.render().plain
        asked = []
        monkeypatch.setattr(updates, "restart", lambda storage: asked.append(1) or (True, "ccc is restarting."))
        await pilot.click("#restart-state")
        await pilot.pause()
        assert asked == [1]  # once: the click is not handled twice
        assert app.is_running  # outside ccc's tmux nothing would start it again: it stays


@pytest.mark.asyncio
async def test_restarting_from_the_tui_quits_it_for_the_loop_of_cccs_tmux_to_start_the_new_one(tmp_path, monkeypatch):
    """The daemon and the API are restarted by systemd, the TUI quits by itself: the loop in ccc's tmux session
    starts the new one in the same window. Restarting its service ended the window, and nothing came back (#447)."""
    from ccc import instance

    app = _app(tmp_path)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        monkeypatch.setattr(updates, "restart_needed", lambda storage: True)
        app.screen.refresh_daemon_state()
        monkeypatch.setattr(updates, "restart", lambda storage: (True, "ccc is restarting."))
        monkeypatch.setattr(instance, "inside_ccc_tmux", lambda: True)
        await pilot.click("#restart-state")
        await pilot.pause()
        assert not app.is_running


@pytest.mark.asyncio
async def test_a_click_on_the_update_line_opens_one_window(tmp_path):
    # The Dashboard's on_click also called its parent's — which Textual calls itself: two windows.
    app = _app(tmp_path)
    updates.save(app.storage, STATE)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.click("#update-state")
        await pilot.pause()
        assert [type(s) for s in app.screen_stack].count(UpdateModal) == 1


@pytest.mark.asyncio
async def test_a_click_in_the_board_view_is_handled_once(tmp_path, monkeypatch):
    # Like the Dashboard's: Board's on_click called its parent's too, which Textual calls itself.
    from ccc.tui.board import BoardScreen
    from ccc.tui.layout import SidebarScreen

    app = _app(tmp_path)
    app.storage.create_board("shop", 1)  # without one the view opens on "New board"
    handled = []
    inherited = SidebarScreen.on_click
    monkeypatch.setattr(SidebarScreen, "on_click", lambda self, event: handled.append(1) or inherited(self, event))
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        app.screen.action_goto("board")
        await pilot.pause()
        assert isinstance(app.screen, BoardScreen)
        # The menu's lists are filled after the view is mounted, which moves the hint down: clicked where it
        # was a moment ago, the click lands in a list (it takes the click) — on a slow CI runner it did.
        hint = app.screen.query_one("#board-layout-hint")
        region = None
        for _ in range(50):
            if region == hint.region:
                break
            region = hint.region
            await pilot.pause(0.05)
        handled.clear()
        await pilot.click("#board-layout-hint")
        await pilot.pause()
        assert handled == [1]


@pytest.mark.asyncio
async def test_the_window_opens_before_git_has_answered(tmp_path, monkeypatch):
    # updates.refusal runs git: the window must not wait for it (Update now stays off until it is known).
    import threading

    app = _app(tmp_path)
    updates.save(app.storage, STATE)
    answer = threading.Event()

    def slow_refusal(storage, *a):
        answer.wait(5)  # then: nothing against updating

    monkeypatch.setattr(updates, "refusal", slow_refusal)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("U")
        await pilot.pause()
        assert isinstance(app.screen, UpdateModal)
        assert "0.2.0 is out" in app.screen.query_one("#update-info", Static).render().plain
        assert app.screen.query_one("#update-apply", Button).disabled
        answer.set()
        await _opened(app, pilot)
        assert not app.screen.query_one("#update-apply", Button).disabled


@pytest.mark.asyncio
async def test_the_window_tells_that_the_last_install_failed(tmp_path, monkeypatch):
    app = _app(tmp_path)
    monkeypatch.setattr(updates, "running_version", lambda: "0.1.0")
    updates.save(app.storage, updates.UpdateState(
        checked_at="2026-10-30T12:00:00", installed="0.1.0", version="0.2.0", notes="Add rate limiting",
        installing="0.2.0", install_error="1"))
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("U")
        await _opened(app, pilot)
        info = app.screen.query_one("#update-info", Static).render().plain
        assert "ccc 0.2.0 is out" in info and "failed (exit code 1)" in info
        assert not app.screen.query_one("#update-apply", Button).disabled  # it can be tried again


def _installing_state():
    from datetime import datetime

    return updates.UpdateState(
        checked_at="2026-10-30T12:00:00", installed="0.1.0", version="0.2.0", notes="Add rate limiting",
        installing="0.2.0", installing_since=datetime.now().isoformat(timespec="seconds"))


async def _info_with(app, pilot, wanted: str) -> str:
    """The window's text once it says `wanted` (the window looks at the install on a timer)."""
    info = ""
    for _ in range(100):
        await pilot.pause(0.05)
        info = app.screen.query_one("#update-info", Static).render().plain
        if wanted in info:
            break
    return info


@pytest.mark.asyncio
async def test_a_failed_install_replaces_the_installing_message_while_the_window_is_open(tmp_path, monkeypatch):
    app = _app(tmp_path)
    monkeypatch.setattr(updates, "running_version", lambda: "0.1.0")
    monkeypatch.setattr("ccc.tui.update.INSTALL_POLL_SECONDS", 0.05)
    updates.save(app.storage, STATE)

    def apply(storage):
        updates.save(storage, _installing_state())
        return True, "Installing ccc 0.2.0 — ccc restarts when that is done."

    monkeypatch.setattr(updates, "apply", apply)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("U")
        await _opened(app, pilot)
        app.screen.query_one("#update-apply", Button).press()
        info = await _info_with(app, pilot, "Installing ccc 0.2.0 —")
        assert "Installing ccc 0.2.0 —" in info and "failed" not in info
        (tmp_path / "update.result").write_text("1 0.2.0\n")  # the installer ended, and not well
        info = await _info_with(app, pilot, "failed (exit code 1)")
        assert "failed (exit code 1)" in info
        assert "Installing ccc 0.2.0 —" not in info  # the green line is gone
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert not app.screen.query_one("#update-apply", Button).disabled  # it can be tried again


@pytest.mark.asyncio
async def test_a_late_answer_of_git_does_not_bring_back_the_installing_message(tmp_path, monkeypatch):
    # On a slow machine the install failed before updates.refusal (git, in a thread) answered: the window was
    # drawn again with the old green "Installing …" under the red failure.
    app = _app(tmp_path)
    monkeypatch.setattr(updates, "running_version", lambda: "0.1.0")
    updates.save(app.storage, _installing_state())
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("U")
        await _opened(app, pilot)
        window = app.screen
        window._installing = "0.2.0"
        window._show(Text("Installing ccc 0.2.0 — ccc restarts when that is done.", style="green"))
        (tmp_path / "update.result").write_text("1 0.2.0\n")  # the installer ended, and not well
        window._set_reason(window._generation, None)
        info = window.query_one("#update-info", Static).render().plain
        assert "failed (exit code 1)" in info and "Installing ccc 0.2.0 —" not in info


@pytest.mark.asyncio
async def test_an_install_found_running_is_followed_to_its_end(tmp_path, monkeypatch):
    app = _app(tmp_path)
    monkeypatch.setattr(updates, "running_version", lambda: "0.1.0")
    monkeypatch.setattr("ccc.tui.update.INSTALL_POLL_SECONDS", 0.05)
    updates.save(app.storage, _installing_state())
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("U")
        await _opened(app, pilot)
        assert "ccc 0.2.0 is out" in app.screen.query_one("#update-info", Static).render().plain
        (tmp_path / "update.result").write_text("0 0.2.0\n")
        info = await _info_with(app, pilot, "ccc 0.2.0 is installed.")
        assert "ccc 0.2.0 is installed." in info and "ccc is up to date." in info
