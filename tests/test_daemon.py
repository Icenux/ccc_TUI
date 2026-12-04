import asyncio
import os
import signal

import pytest

from ccc.daemon import _run
from ccc.models import RunStatus
from ccc.orchestrator import enqueue_prompt
from ccc.runner import RunResult
from ccc.storage import Storage


@pytest.mark.asyncio
async def test_daemon_processes_prequeued_prompt_and_stops_on_sigterm(tmp_path):
    db_path = str(tmp_path / "daemon.db")
    project_dir = tmp_path / "daemon-proj"
    project_dir.mkdir()
    storage = Storage(db_path)
    enqueue_prompt(storage, str(project_dir), "hello")

    calls = []

    async def fake_run(project_path, session_id, prompt, resume, launch_flags=None, first_run_flags=None):
        calls.append(prompt)
        return RunResult(status=RunStatus.SUCCESS, result_text="done")

    async def send_sigterm_once_processed():
        for _ in range(50):
            await asyncio.sleep(0.01)
            if calls:
                break
        os.kill(os.getpid(), signal.SIGTERM)

    await asyncio.wait_for(
        asyncio.gather(_run(db_path, run_fn=fake_run), send_sigterm_once_processed()),
        timeout=5,
    )

    assert calls == ["hello"]
    queue = storage.get_queue_by_path(str(project_dir))
    runs = storage.runs_for_queue(queue.id)
    assert len(runs) == 1
    assert runs[0].status == RunStatus.SUCCESS


async def test_backup_loop_survives_a_failure_of_telling_about_a_failed_backup(tmp_path, monkeypatch):
    """Telling reads its settings from the same database: when that raises too, the loop must go on."""
    from ccc import daemon

    backups = []

    def failing_backup(db_path, out_dir):
        backups.append(db_path)
        raise OSError("disk full")

    told = []

    def failing_tell(notifier, exc):
        told.append(exc)
        if len(told) == 1:
            raise RuntimeError("database is locked")

    monkeypatch.setattr(daemon, "daily_backup", failing_backup)
    monkeypatch.setattr(daemon.watch, "backup_failed", failing_tell)
    task = asyncio.create_task(daemon.backup_loop("x.db", tmp_path, interval=0.01, notifier=object()))
    for _ in range(200):
        await asyncio.sleep(0.01)
        if len(backups) >= 4:
            break
    assert not task.done()  # still checking
    task.cancel()
    assert len(backups) >= 4
    assert len(told) == 2  # the one that failed is tried again; once told, not again that day


async def test_update_loop_starts_even_when_the_last_check_time_cannot_be_read(tmp_path, monkeypatch):
    from ccc import daemon, updates

    looked = []

    def locked(storage):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(updates, "seconds_until_next_check", locked)
    monkeypatch.setattr(daemon, "UPDATE_FIRST_CHECK_SECONDS", 0.0)
    monkeypatch.setattr(daemon, "update_tick", lambda storage, notifier: looked.append(True))
    task = asyncio.create_task(daemon.update_loop(Storage(tmp_path / "h.db"), None, interval=0.01))
    for _ in range(200):
        await asyncio.sleep(0.01)
        if looked:
            break
    assert looked and not task.done()
    task.cancel()


def test_both_daemon_units_leave_the_tmux_server_alive_on_restart():
    """The tmux server with the conversations lives in the daemon unit's cgroup: only the daemon itself may be
    stopped on a restart, whichever way ccc was installed (the package's unit, bin/install.sh's template)."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for unit in ("deploy/systemd/ccc.service", "packaging/files/ccc.service"):
        assert "\nKillMode=process\n" in (root / unit).read_text(), unit
