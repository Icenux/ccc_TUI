"""The daemon moves a conversation to another account when asked (#416)."""
import asyncio
from datetime import datetime, timedelta

import pytest

from ccc import account_switch, managed_sessions as ms, profiles
from ccc.launch_options import DEFAULT_SELECTION
from ccc.models import QueueStatus, RunStatus
from ccc.orchestrator import DEFAULT_CONTINUE_TEXT, Orchestrator, start_conversation
from ccc.runner import RunResult
from ccc.storage import Storage
from test_orchestrator_remote_control import FakeTmux, _until


@pytest.fixture
def storage(tmp_path):
    return Storage(tmp_path / "t.db")


@pytest.fixture
def project_dir(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    return str(d)


@pytest.fixture
def work(tmp_path):
    for folder in (profiles.default_config_dir(), tmp_path / "claude-work"):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".credentials.json").write_text("{}")
    return profiles.add("work", str(tmp_path / "claude-work"))


@pytest.fixture
def tmux(monkeypatch):
    monkeypatch.setattr("ccc.orchestrator.POLL_INTERVAL_SECONDS", 0.02)
    monkeypatch.setattr("ccc.orchestrator.MAINTENANCE_INTERVAL_SECONDS", 0)
    monkeypatch.setattr("ccc.orchestrator.DELIVERY_SETTLE_SECONDS", 0.05)
    fake = FakeTmux()
    fake.install(monkeypatch)
    fake.profiles = []
    fake.ended = []
    started = ms.start

    def start(queue, command):
        fake.profiles.append(queue.profile)
        started(queue, command)

    monkeypatch.setattr(ms, "start", start)
    monkeypatch.setattr(ms, "end", lambda qid: (fake.running.discard(qid), fake.ended.append(qid)))
    return fake


def _transcript(session_id):
    path = profiles.default_config_dir() / "projects" / "-proj" / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"type": "user"}\n')
    return path


async def _run(storage, body, run_fn=None):
    async def never(*a, **k):
        raise AssertionError("not run headless here")

    orch = Orchestrator(storage, run_fn=run_fn or never)
    await orch.start_all()
    try:
        await body()
    finally:
        await orch.stop_all()


async def test_interactive_conversation_ends_copies_and_starts_under_the_new_account(storage, project_dir, tmux, work,
                                                                                   monkeypatch):
    emitted = []
    monkeypatch.setattr("ccc.ccc_events.emit", lambda storage, name, data: emitted.append((name, data)))
    q = start_conversation(storage, project_dir, DEFAULT_SELECTION)
    _transcript(q.session_id)

    async def body():
        assert await _until(lambda: tmux.started)
        account_switch.request(storage, q.id, "work")
        assert await _until(lambda: len(tmux.started) == 2)

    await _run(storage, body)
    assert tmux.ended == [q.id]
    assert tmux.profiles == ["", "work"]
    assert tmux.started[1][:3] == ["claude", "--resume", q.session_id]
    after = storage.get_queue(q.id)
    assert (after.profile, after.switch_to) == ("work", None)
    assert (work.config_dir / "projects" / "-proj" / f"{q.session_id}.jsonl").exists()
    switched = [data for name, data in emitted if name == "account.switched"]
    assert switched and (switched[0]["from"], switched[0]["to"], switched[0]["reason"]) == ("", "work", "manual")


async def test_the_switch_waits_while_claude_works(storage, project_dir, tmux, work):
    q = start_conversation(storage, project_dir, DEFAULT_SELECTION)
    _transcript(q.session_id)

    async def body():
        assert await _until(lambda: tmux.started)
        tmux.status = "busy"
        assert await _until(lambda: storage.get_queue(q.id).live_busy)
        storage.request_account_switch(q.id, "work")  # as if asked a moment before it got busy
        await asyncio.sleep(0.2)
        assert tmux.ended == [] and storage.get_queue(q.id).profile == ""
        tmux.status = "idle"
        assert await _until(lambda: storage.get_queue(q.id).profile == "work")

    await _run(storage, body)


async def test_a_conversation_waiting_at_a_limit_goes_on_with_its_continue(storage, project_dir, tmux, work):
    q = start_conversation(storage, project_dir, DEFAULT_SELECTION)
    _transcript(q.session_id)
    storage.add_queue_item_front(q.id, DEFAULT_CONTINUE_TEXT)
    storage.update_queue_status(q.id, QueueStatus.WAITING_RETRY, next_retry_at=datetime.now() + timedelta(hours=3))

    async def body():
        account_switch.request(storage, q.id, "work")
        assert await _until(lambda: tmux.pasted == [DEFAULT_CONTINUE_TEXT])

    await _run(storage, body)
    after = storage.get_queue(q.id)
    assert after.profile == "work" and after.next_retry_at is None


async def test_a_headless_conversation_runs_its_next_task_under_the_new_account(storage, project_dir, work,
                                                                              monkeypatch):
    monkeypatch.setattr("ccc.orchestrator.POLL_INTERVAL_SECONDS", 0.02)
    q = start_conversation(storage, project_dir, DEFAULT_SELECTION, interactive=False)
    calls = []

    async def fake_run(project_path, session_id, prompt, resume, launch_flags=None, first_run_flags=None, **extra):
        calls.append(extra.get("profile", ""))
        return RunResult(status=RunStatus.SUCCESS, result_text="ok")

    async def body():
        account_switch.request(storage, q.id, "work")
        assert await _until(lambda: storage.get_queue(q.id).profile == "work")
        storage.add_queue_item(q.id, "next")
        assert await _until(lambda: calls)

    await _run(storage, body, run_fn=fake_run)
    assert calls == ["work"]


async def test_a_switch_to_an_account_gone_meanwhile_is_dropped(storage, project_dir, tmux, work):
    q = start_conversation(storage, project_dir, DEFAULT_SELECTION)

    async def body():
        assert await _until(lambda: tmux.started)
        account_switch.request(storage, q.id, "work")
        profiles.remove("work")
        assert await _until(lambda: storage.get_queue(q.id).switch_to is None)

    await _run(storage, body)
    assert storage.get_queue(q.id).profile == "" and tmux.ended == []


async def test_ended_claude_code_stays_ended(storage, project_dir, tmux, work):
    q = start_conversation(storage, project_dir, DEFAULT_SELECTION)
    _transcript(q.session_id)
    storage.set_claude_stopped(q.id, True)

    async def body():
        account_switch.request(storage, q.id, "work")
        assert await _until(lambda: storage.get_queue(q.id).profile == "work")
        await asyncio.sleep(0.2)

    await _run(storage, body)
    assert tmux.started == [] and storage.get_queue(q.id).claude_stopped


# --- by itself at a usage limit -------------------------------------------------------------------

def _usage(percent):
    from datetime import timezone

    from ccc.usage_api import ProUsage, WindowUsage

    at = datetime.now(timezone.utc) + timedelta(hours=2)
    return ProUsage(WindowUsage(percent, at), WindowUsage(10, at), [])


@pytest.fixture
def usage(monkeypatch):
    figures = {"": _usage(100), "work": _usage(20)}
    monkeypatch.setattr("ccc.orchestrator.get_pro_usage", lambda force_refresh=False, profile="": figures.get(profile))
    return figures


@pytest.mark.parametrize("globally, own, switches", [
    (True, None, True), (False, None, False), (False, True, True), (True, False, False),
])
async def test_at_a_limit_on_screen_it_moves_when_allowed(storage, project_dir, tmux, work, usage, globally, own,
                                                          switches):
    from test_orchestrator_remote_control import LIMIT_PANE

    account_switch.set_globally_allowed(storage, globally)
    q = start_conversation(storage, project_dir, DEFAULT_SELECTION)
    storage.set_queue_switch_account(q.id, own)
    _transcript(q.session_id)

    async def body():
        assert await _until(lambda: tmux.started)
        tmux.pane_text = LIMIT_PANE
        if switches:
            assert await _until(lambda: storage.get_queue(q.id).profile == "work")
            tmux.pane_text = ""
            assert await _until(lambda: tmux.pasted == [DEFAULT_CONTINUE_TEXT])
        else:
            assert await _until(lambda: storage.get_queue(q.id).status == QueueStatus.WAITING_RETRY)
            assert storage.get_queue(q.id).profile == ""

    await _run(storage, body)
    if switches:
        assert tmux.profiles[-1] == "work"


async def test_without_an_account_with_room_it_waits(storage, project_dir, tmux, work, usage):
    from test_orchestrator_remote_control import LIMIT_PANE

    usage["work"] = _usage(100)
    account_switch.set_globally_allowed(storage, True)
    q = start_conversation(storage, project_dir, DEFAULT_SELECTION)

    async def body():
        assert await _until(lambda: tmux.started)
        tmux.pane_text = LIMIT_PANE
        assert await _until(lambda: storage.get_queue(q.id).status == QueueStatus.WAITING_RETRY)

    await _run(storage, body)
    assert storage.get_queue(q.id).profile == ""


async def test_a_task_that_cant_start_for_the_limit_starts_under_another_account(storage, project_dir, work, usage,
                                                                                 monkeypatch):
    monkeypatch.setattr("ccc.orchestrator.POLL_INTERVAL_SECONDS", 0.02)
    account_switch.set_globally_allowed(storage, True)
    q = start_conversation(storage, project_dir, DEFAULT_SELECTION, interactive=False)
    calls = []

    async def fake_run(project_path, session_id, prompt, resume, launch_flags=None, first_run_flags=None, **extra):
        calls.append(extra.get("profile", ""))
        return RunResult(status=RunStatus.SUCCESS, result_text="ok")

    async def body():
        storage.add_queue_item(q.id, "go")
        assert await _until(lambda: calls)

    await _run(storage, body, run_fn=fake_run)
    assert calls == ["work"]


async def test_the_reserve_moves_it_too(storage, project_dir, work, usage, monkeypatch):
    monkeypatch.setattr("ccc.orchestrator.POLL_INTERVAL_SECONDS", 0.02)
    usage[""] = _usage(85)
    storage.set_setting("usage_reserve", "80")
    account_switch.set_globally_allowed(storage, True)
    q = start_conversation(storage, project_dir, DEFAULT_SELECTION, interactive=False)
    calls = []

    async def fake_run(project_path, session_id, prompt, resume, launch_flags=None, first_run_flags=None, **extra):
        calls.append(extra.get("profile", ""))
        return RunResult(status=RunStatus.SUCCESS, result_text="ok")

    async def body():
        storage.add_queue_item(q.id, "go")
        assert await _until(lambda: calls)

    await _run(storage, body, run_fn=fake_run)
    assert calls == ["work"]


async def test_a_running_status_left_from_the_last_task_does_not_hold_the_switch(storage, project_dir, work,
                                                                                 monkeypatch):
    monkeypatch.setattr("ccc.orchestrator.POLL_INTERVAL_SECONDS", 0.02)
    q = start_conversation(storage, project_dir, DEFAULT_SELECTION, interactive=False)
    storage.update_queue_status(q.id, QueueStatus.RUNNING)  # as the loop leaves it right after a task
    storage.request_account_switch(q.id, "work")

    async def body():
        assert await _until(lambda: storage.get_queue(q.id).profile == "work")

    await _run(storage, body)
