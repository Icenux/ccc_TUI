"""ccc upgraded by pacman / apt under its running processes: the TUI, the daemon and the API restart onto the new
code by themselves (pacman restarts nothing; before, only screens opened for the first time came from the new files)."""
import asyncio
import threading
import time

import pytest

from ccc import api, daemon, updates
from ccc.models import QueueStatus
from ccc.storage import Storage
from ccc.tui import app as app_module
from ccc.tui.app import CCContinueApp


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "history.db"))


@pytest.fixture
def upgraded(monkeypatch):
    """The code loaded is 0.2.1, the package on disk is 0.2.2."""
    monkeypatch.setattr(updates, "__version__", "0.2.1")
    monkeypatch.setattr(updates, "version_on_disk", lambda: "0.2.2")
    monkeypatch.setenv("INVOCATION_ID", "0123")


def test_upgraded_under_me_compares_the_loaded_code_with_the_files():
    assert updates.upgraded_under_me("0.2.1", "0.2.2")
    assert not updates.upgraded_under_me("0.2.2", "0.2.2")
    assert not updates.upgraded_under_me("0.0.0-dev", "0.2.2")  # a checkout
    assert not updates.upgraded_under_me("0.2.1", "0.0.0-dev")
    assert updates.UPGRADED_EXIT != 0  # systemd's Restart=on-failure starts it again


# --- the daemon ------------------------------------------------------------------------------------------------------

async def _loop(storage, stop):
    await asyncio.wait_for(daemon.upgrade_loop(storage, stop, interval=0.01), timeout=0.3)


@pytest.mark.asyncio
async def test_the_daemon_stops_after_an_upgrade_and_waits_for_a_running_task(storage, upgraded):
    queue = storage.create_queue("shop", "/tmp", "s1")
    storage.update_queue_status(queue.id, QueueStatus.RUNNING)
    stop = asyncio.Event()
    with pytest.raises(asyncio.TimeoutError):
        await _loop(storage, stop)  # stopping would stop the task
    assert not stop.is_set()
    storage.update_queue_status(queue.id, QueueStatus.IDLE)
    await _loop(storage, stop)
    assert stop.is_set()


@pytest.mark.asyncio
async def test_the_daemon_stays_when_nothing_would_start_it_again(storage, upgraded, monkeypatch):
    monkeypatch.delenv("INVOCATION_ID")  # not run by systemd
    stop = asyncio.Event()
    with pytest.raises(asyncio.TimeoutError):
        await _loop(storage, stop)
    assert not stop.is_set()


def test_the_daemon_exits_for_systemd_to_start_it_again(monkeypatch):
    monkeypatch.setattr(daemon, "run_daemon", lambda db_path: True)
    with pytest.raises(SystemExit) as exit_:
        daemon.main()
    assert exit_.value.code == updates.UPGRADED_EXIT


# --- the API ---------------------------------------------------------------------------------------------------------

def test_the_api_stops_serving_after_an_upgrade(upgraded):
    class Server:
        stopped = False

        def shutdown(self):
            self.stopped = True

    server, flag = Server(), threading.Event()
    api._stop_when_upgraded(server, flag, interval=0.01)
    assert server.stopped and flag.is_set()


def test_api_serve_exits_with_the_upgrade_code(tmp_path, monkeypatch):
    from argparse import Namespace

    from ccc import api_cli

    monkeypatch.setattr(api, "serve", lambda *a: True)
    args = Namespace(api_command="serve", host="127.0.0.1", port=0)
    assert api_cli.run(None, str(tmp_path / "history.db"), args) == updates.UPGRADED_EXIT


# --- the TUI ---------------------------------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_tui_restarts_onto_the_new_code_only_when_you_leave_it_alone(tmp_path, upgraded, monkeypatch):
    app = CCContinueApp(str(tmp_path / "history.db"))
    exits = []
    monkeypatch.setattr(app, "exit", lambda *a, **k: exits.append(True))
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        await pilot.press("down")
        assert not app.restart_if_upgraded() and exits == []  # you just pressed a key
        app._last_input = time.monotonic() - app_module.UPGRADE_IDLE_SECONDS - 1  # a minute without you
        monkeypatch.setattr(updates, "version_on_disk", lambda: "0.2.1")
        assert not app.restart_if_upgraded()  # not upgraded
        monkeypatch.setattr(updates, "version_on_disk", lambda: "0.2.2")
        assert app.restart_if_upgraded() and exits == [True]


@pytest.mark.asyncio
async def test_the_tui_keeps_an_open_window_and_text_you_have_not_sent(tmp_path, upgraded, monkeypatch):
    from textual.screen import ModalScreen
    from textual.widgets import Input

    class Window(ModalScreen):
        def compose(self):
            yield Input(id="box")

    app = CCContinueApp(str(tmp_path / "history.db"))
    monkeypatch.setattr(app, "exit", lambda *a, **k: None)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        app._last_input = time.monotonic() - app_module.UPGRADE_IDLE_SECONDS - 1  # a minute without you
        await app.push_screen(Window())
        await pilot.pause()
        assert app.busy_for_restart()  # a window is open
        app.pop_screen()
        await pilot.pause()
        box = Input()
        await app.screen.mount(box)
        box.focus()
        box.value = "half a message"
        await pilot.pause()
        assert app.busy_for_restart()
        box.value = ""
        assert not app.busy_for_restart()
