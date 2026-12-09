"""ccc's own notifications (#268): kept in the database whatever Telegram / Discord do, shown on the desktop by the
daemon with ccc's sound, in the TUI (corner note, Notifications view I), in a terminal logged in over SSH (OSC 777
through tmux), and by `ccc notifications`."""
import argparse
import asyncio
import io
import json
import wave
from pathlib import Path

import pytest
from textual.widgets import DataTable

from ccc import local_notify, notifications_cli
from ccc.notify import CAT_ATTENTION, CAT_QUEUE, CAT_STARTED, TELEGRAM_CHAT_KEY, TELEGRAM_TOKEN_KEY, Notifier, \
    set_category_states
from ccc.storage import Storage


@pytest.fixture
def storage(tmp_path):
    return Storage(tmp_path / "history.db")


# --- kept -------------------------------------------------------------------------------------------------------


def test_kept_without_any_service_and_counted_as_told(storage):
    notifier = Notifier(storage)
    assert notifier.configured(CAT_QUEUE)
    assert notifier.send_now("✅ done", CAT_QUEUE) is True
    [row] = storage.list_notifications()
    assert (row["text"], row["category"], row["read"]) == ("✅ done", CAT_QUEUE, False)


def test_a_test_message_and_a_kind_switched_off_are_not_kept(storage):
    notifier = Notifier(storage)
    notifier.send_now("test")  # no category: a service's test message
    assert notifier.send_now("started", CAT_STARTED) is False  # off by default, as for Telegram
    set_category_states(storage, local_notify.CHANNEL, {CAT_QUEUE: False})
    assert notifier.send_now("done", CAT_QUEUE) is False
    assert storage.list_notifications() == []


def test_kept_text_is_masked_like_what_leaves_ccc(storage):
    storage.set_setting(TELEGRAM_TOKEN_KEY, "123456:SECRETSECRETSECRET")
    storage.set_setting(TELEGRAM_CHAT_KEY, "42")
    sent = []
    Notifier(storage, sender=lambda token, chat, text: sent.append(text)).send_now(
        "token 123456:SECRETSECRETSECRET leaked", CAT_QUEUE)
    [row] = storage.list_notifications()
    assert "SECRETSECRETSECRET" not in row["text"] and row["text"] == sent[0]


def test_the_daemons_fire_and_forget_keeps_it_too(storage):
    async def run():
        notifier = Notifier(storage)
        notifier.notify("✋ needs you", CAT_ATTENTION)
        await notifier.drain()

    asyncio.run(run())
    assert [r["text"] for r in storage.list_notifications()] == ["✋ needs you"]


def test_storage_lists_after_an_id_marks_read_deletes_and_keeps_the_newest(storage, monkeypatch):
    monkeypatch.setattr(Storage, "NOTIFICATIONS_KEEP", 3)
    ids = [storage.add_notification(f"n{i}", CAT_QUEUE) for i in range(5)]
    assert [r["text"] for r in storage.list_notifications()] == ["n4", "n3", "n2"]
    assert [r["text"] for r in storage.list_notifications(after=ids[2])] == ["n3", "n4"]
    assert storage.last_notification_id() == ids[-1]
    assert storage.unread_notifications() == 3
    assert storage.mark_notifications_read([ids[3]]) == 1
    assert storage.unread_notifications() == 2
    assert storage.mark_notifications_read() == 2
    assert storage.delete_notifications([ids[4]]) == 1
    assert storage.delete_notifications() == 2
    assert storage.list_notifications() == []


# --- the desktop -----------------------------------------------------------------------------------------------


def _delivery(storage, available=True, remote=None):
    shown, played = [], []
    delivery = local_notify.DesktopDelivery(storage, show=lambda *a: shown.append(a), sound=lambda: played.append(1),
                                            available=lambda: available,
                                            remote_sound=(lambda: remote.append(1)) if remote is not None else lambda: 0,
                                            sweep=lambda: [])
    return delivery, shown, played


def test_desktop_shows_only_what_came_after_the_daemon_started_with_one_sound(storage):
    storage.add_notification("old", CAT_QUEUE)
    delivery, shown, played = _delivery(storage)
    assert delivery.tick() == []
    storage.add_notification("done", CAT_QUEUE)
    storage.add_notification("approve?", CAT_ATTENTION)
    delivery.tick()
    assert shown == [("ccc · Queue", "done", False), ("ccc · Needs you", "approve?", True)]
    assert played == [1]
    delivery.tick()
    assert len(shown) == 2


def test_desktop_and_sound_can_be_switched_off_and_nothing_without_a_desktop(storage):
    delivery, shown, played = _delivery(storage)
    local_notify.set_switch(storage, local_notify.SOUND_KEY, False)
    storage.add_notification("a", CAT_QUEUE)
    delivery.tick()
    assert len(shown) == 1 and played == []
    local_notify.set_switch(storage, local_notify.DESKTOP_KEY, False)
    storage.add_notification("b", CAT_QUEUE)
    delivery.tick()
    assert len(shown) == 1
    headless, shown, _played = _delivery(storage, available=False)
    storage.add_notification("c", CAT_QUEUE)
    headless.tick()
    assert shown == []


def test_the_sound_goes_over_ssh_once_a_batch_also_without_a_desktop(storage):
    remote = []
    delivery, shown, played = _delivery(storage, available=False, remote=remote)
    storage.add_notification("a", CAT_QUEUE)
    storage.add_notification("b", CAT_QUEUE)
    delivery.tick()
    assert remote == [1] and shown == [] and played == []
    local_notify.set_switch(storage, local_notify.SSH_SOUND_KEY, False)
    storage.add_notification("c", CAT_QUEUE)
    delivery.tick()
    assert remote == [1]


def test_left_over_sockets_are_swept_every_few_seconds_without_notifications(storage):
    swept = []
    delivery = local_notify.DesktopDelivery(storage, show=lambda *a: None, sound=lambda: None,
                                            available=lambda: True, remote_sound=lambda: 0,
                                            sweep=lambda: swept.append(1))
    for _ in range(local_notify.SWEEP_TICKS * 2):
        delivery.tick()
    assert swept == [1, 1]


def _socket(path):
    import socket

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.listen(1)
    return server


@pytest.fixture
def short_dir():
    """AF_UNIX paths are short (108 bytes): pytest's tmp_path can be too long."""
    import shutil
    import tempfile

    path = Path(tempfile.mkdtemp(prefix="ccc-", dir="/tmp"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_ssh_sound_sockets_are_this_users_live_ones_and_a_stale_one_is_removed(short_dir, monkeypatch):
    monkeypatch.setattr(local_notify, "_user", lambda: "user")
    live = _socket(short_dir / "ccc-sound-user-pc.sock")
    _socket(short_dir / "ccc-sound-user-old.sock").close()  # the connection has ended, the file stays
    other = _socket(short_dir / "ccc-sound-someone-pc.sock")
    (short_dir / "ccc-sound-user-file.sock").write_text("not a socket")
    try:
        assert [p.name for p in local_notify.ssh_sound_sockets(short_dir)] == ["ccc-sound-user-pc.sock"]
        assert not (short_dir / "ccc-sound-user-old.sock").exists()
        assert (short_dir / "ccc-sound-user-file.sock").exists()
    finally:
        live.close()
        other.close()


def test_play_over_ssh_plays_on_each_computer_with_paplay(monkeypatch):
    calls = []
    monkeypatch.setattr(local_notify.shutil, "which", lambda name: "/usr/bin/" + name)
    sockets = [Path("/tmp/ccc-sound-user-a.sock"), Path("/tmp/ccc-sound-user-b.sock")]
    assert local_notify.play_over_ssh(sockets, spawn=lambda command, **kw: calls.append((command, kw["env"]))) == 2
    assert [c[0][0] for c in calls] == ["paplay", "paplay"]
    assert [c[1]["PULSE_SERVER"] for c in calls] == ["unix:/tmp/ccc-sound-user-a.sock",
                                                      "unix:/tmp/ccc-sound-user-b.sock"]
    monkeypatch.setattr(local_notify.shutil, "which", lambda name: None)
    assert local_notify.play_over_ssh(sockets, spawn=lambda *a, **kw: calls.append(a)) == 0
    assert local_notify.play_over_ssh([], spawn=lambda *a, **kw: calls.append(a)) == 0


def test_notify_send_gets_the_text_after_a_double_dash(monkeypatch):
    calls = []

    class Done:
        returncode = 0

    assert local_notify.show_desktop("ccc · Queue", "-rf done", True,
                                     run=lambda command, **kw: calls.append(command) or Done())
    command = calls[0]
    assert command[0] == "notify-send" and "--urgency=critical" in command
    assert command[-3:] == ["--", "ccc · Queue", "-rf done"]


def test_desktop_needs_notify_send_and_a_session_bus(monkeypatch, tmp_path):
    monkeypatch.setattr(local_notify.shutil, "which", lambda name: None)
    assert not local_notify.desktop_available({"DBUS_SESSION_BUS_ADDRESS": "unix:path=/x"})
    monkeypatch.setattr(local_notify.shutil, "which", lambda name: "/usr/bin/" + name)
    assert local_notify.desktop_available({"DBUS_SESSION_BUS_ADDRESS": "unix:path=/x"})


def test_the_first_player_there_is_plays_the_sound(monkeypatch):
    monkeypatch.setattr(local_notify.shutil, "which", lambda name: name if name in ("paplay", "aplay") else None)
    assert local_notify.player_command(local_notify.sound_path())[0] == "paplay"
    monkeypatch.setattr(local_notify.shutil, "which", lambda name: None)
    assert local_notify.player_command(local_notify.sound_path()) is None
    assert local_notify.play_sound() is False


def test_the_sound_is_shipped_short_and_not_clipped():
    with wave.open(str(local_notify.sound_path())) as sound:
        assert sound.getnchannels() in (1, 2) and (sound.getsampwidth(), sound.getframerate()) == (2, 44100)
        assert 0.5 < sound.getnframes() / sound.getframerate() < 2
        frames = sound.readframes(sound.getnframes())
    samples = memoryview(frames).cast("h")
    assert max(abs(s) for s in samples) < 32000


# --- the terminal over SSH ---------------------------------------------------------------------------------------


def test_osc_notification_cannot_be_ended_early_by_its_text():
    sequence = local_notify.osc_notification("ccc · a;b", "evil\x1b]52;c;AAAA\x07\nnext")
    body = sequence[len("\x1b]777;notify;"):-2]
    assert sequence.endswith("\x1b\\") and "\x1b" not in body and "\x07" not in body and "\n" not in body
    assert body.startswith("ccc · a,b;")


def test_tmux_passthrough_doubles_every_escape():
    assert local_notify.tmux_passthrough("\x1b]777;notify;t;b\x1b\\") == "\x1bPtmux;\x1b\x1b]777;notify;t;b\x1b\x1b\\\x1b\\"


def test_only_a_client_started_over_ssh_counts_as_remote():
    envs = {1: {"TERM": "foot"}, 2: {"SSH_CONNECTION": "10.0.0.2 5000 10.0.0.1 22"}}
    assert not local_notify.remote_client_attached([1], environ=envs.get)
    assert local_notify.remote_client_attached([1, 2], environ=envs.get)
    assert not local_notify.remote_client_attached([], environ=envs.get)


# --- ccc notifications ----------------------------------------------------------------------------------------------


def _args(**kw):
    return argparse.Namespace(**{"limit": 20, "follow": False, "json": False, "read": False, "sound": False, **kw})


def test_cli_lists_oldest_first_and_as_json(storage, capsys):
    storage.add_notification("first", CAT_QUEUE)
    storage.add_notification("second", CAT_ATTENTION)
    assert notifications_cli.run(storage, _args(limit=1)) == 0
    assert capsys.readouterr().out.strip().endswith("ccc · Needs you: second")
    notifications_cli.run(storage, _args(json=True))
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(r["text"], r["title"]) for r in lines] == [("first", "ccc · Queue"), ("second", "ccc · Needs you")]


def test_cli_follow_prints_only_what_comes_new(storage, capsys):
    storage.add_notification("old", CAT_QUEUE)

    def sleep(_seconds):
        storage.add_notification("new", CAT_QUEUE)

    notifications_cli.run(storage, _args(limit=0, follow=True, json=True), sleep=sleep, rounds=1)
    assert [json.loads(line)["text"] for line in capsys.readouterr().out.splitlines()] == ["new"]


def test_cli_writes_the_sound_and_marks_read(storage, monkeypatch):
    out = io.BytesIO()
    monkeypatch.setattr("sys.stdout", io.TextIOWrapper(out))
    notifications_cli.run(storage, _args(sound=True))
    assert out.getvalue() == local_notify.sound_path().read_bytes()
    storage.add_notification("x", CAT_QUEUE)
    notifications_cli.run(storage, _args(read=True))
    assert storage.unread_notifications() == 0


# --- the TUI ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def _offline(monkeypatch, tmp_path):
    monkeypatch.setattr("ccc.tui.session_picker.discover_sessions", lambda: [])
    monkeypatch.setattr("ccc.tui.analytics.get_pro_usage", lambda: None)
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path / "projects")


def _popups(app):
    from ccc.tui.notification_popup import NotificationPopup

    return [(p.border_title, p.text, p.has_class("-urgent")) for p in app.screen.query(NotificationPopup)]


@pytest.mark.asyncio
async def test_tui_shows_its_own_window_and_lists_it_in_the_view(tmp_path, monkeypatch, _offline):
    from ccc.tui.app import CCContinueApp
    from ccc.tui.notifications_page import NotificationsScreen

    Storage(tmp_path / "history.db").add_notification("from before", CAT_QUEUE)
    app = CCContinueApp(str(tmp_path / "history.db"))
    terminal = []
    monkeypatch.setattr(CCContinueApp, "_terminal_is_remote", staticmethod(lambda: True))
    monkeypatch.setattr(app, "terminal_notification", lambda heading, text: terminal.append(text))
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        app.storage.add_notification("✋ approve", CAT_ATTENTION)
        app.storage.add_notification("done", CAT_QUEUE)
        app.check_notifications()
        await app.workers.wait_for_complete()
        await pilot.pause()
        # Newest on top, the urgent one marked.
        assert _popups(app) == [("🔔 ccc · Queue", "done", False),
                                ("🔔 ccc · Needs you", "✋ approve", True)]
        assert terminal == ["✋ approve", "done"]
        await pilot.press("I")
        await pilot.pause()
        assert isinstance(app.screen, NotificationsScreen)
        table = app.screen.query_one("#notifications-table", DataTable)
        assert table.row_count == 3
        assert app.storage.unread_notifications() == 0
        await pilot.press("delete")
        await pilot.pause()
        assert [r["text"] for r in app.storage.list_notifications()] == ["✋ approve", "from before"]


@pytest.mark.asyncio
async def test_tui_window_keeps_three_and_a_click_opens_the_view(tmp_path, monkeypatch, _offline):
    from ccc.tui.app import CCContinueApp
    from ccc.tui.notification_popup import NotificationPopup
    from ccc.tui.notifications_page import NotificationsScreen

    app = CCContinueApp(str(tmp_path / "history.db"))
    monkeypatch.setattr(CCContinueApp, "_terminal_is_remote", staticmethod(lambda: False))
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        for n in range(5):
            app.storage.add_notification(f"n{n}", CAT_QUEUE)
        app.check_notifications()
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert [text for _t, text, _u in _popups(app)] == ["n4", "n3", "n2"]
        await pilot.click(NotificationPopup)
        await pilot.pause()
        assert isinstance(app.screen, NotificationsScreen)


@pytest.mark.asyncio
async def test_tui_window_can_be_switched_off(tmp_path, monkeypatch, _offline):
    from ccc.tui.app import CCContinueApp

    storage = Storage(tmp_path / "history.db")
    local_notify.set_switch(storage, local_notify.TOAST_KEY, False)
    app = CCContinueApp(str(tmp_path / "history.db"))
    monkeypatch.setattr(CCContinueApp, "_terminal_is_remote", staticmethod(lambda: False))
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        app.storage.add_notification("done", CAT_QUEUE)
        app.check_notifications()
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert _popups(app) == []
