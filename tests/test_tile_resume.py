"""What ran in a board's shell tile, offered again after a restart (#412): processes from a fake /proc,
the record's life (running → prompt → restart → offer), the line typed to resume, the saved screen."""
import json
import os
import stat
from datetime import datetime

import pytest

from ccc import managed_sessions, tile_resume
from ccc.storage import Storage

SHELL = 100
BOOT = "boot-1"


class FakeProc:
    """A /proc of a tile's shell and what runs under it."""

    def __init__(self, root):
        self.root = root
        (root / "sys" / "kernel" / "random").mkdir(parents=True)
        self.boot(BOOT)

    def boot(self, boot_id: str) -> None:
        (self.root / "sys" / "kernel" / "random" / "boot_id").write_text(boot_id + "\n")

    def add(self, pid: int, comm: str, ppid: int, argv: list[str], group: int | None = None, tpgid: int = -1,
            started: int = 5000, cwd: str | None = None, env: dict | None = None):
        folder = self.root / str(pid)
        folder.mkdir(exist_ok=True)
        fields = ["S", ppid, group or pid, SHELL, 34816, tpgid, *[0] * 13, started, 0, 0]
        (folder / "stat").write_text(f"{pid} ({comm}) " + " ".join(map(str, fields)) + "\n")
        (folder / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
        (folder / "environ").write_bytes(b"\0".join(f"{k}={v}".encode() for k, v in (env or {}).items()))
        if cwd:
            target = folder / "cwd"
            if target.is_symlink():
                target.unlink()
            os.symlink(cwd, target)

    def remove(self, pid: int) -> None:
        folder = self.root / str(pid)
        for child in folder.iterdir():
            child.unlink()
        folder.rmdir()

    def shell(self, foreground: int | None = None, started: int = 5000) -> None:
        """The tile's shell; `foreground`: the job running in its terminal (None: at its prompt)."""
        self.add(SHELL, "bash", 1, ["-bash"], tpgid=foreground or SHELL, started=started)


@pytest.fixture
def proc(tmp_path):
    return FakeProc(tmp_path / "proc")


@pytest.fixture
def storage(tmp_path):
    return Storage(tmp_path / "ccc.db")


def _tile(storage, folder="/home/user/projekty/proj") -> int:
    board = storage.create_board("Board", 2)
    tiles = storage.set_board_tiles(board.id, [(None, None, folder)])
    return tiles[0].id


def _identity(proc, started=5000, boot=BOOT) -> str:
    return f"{boot}/{SHELL}/{started}"


# --- what runs in the foreground --------------------------------------------------------

def test_a_shell_at_its_prompt_runs_nothing(proc):
    proc.shell()
    assert tile_resume.foreground(SHELL, proc.root) is None
    assert tile_resume.observe(SHELL, {}, (), proc.root) is None


def test_a_command_is_recorded_with_its_folder(proc):
    from ccc import tile_agents

    proc.shell(foreground=200)
    proc.add(200, "npm", SHELL, ["npm", "run", "dev"], tpgid=200, cwd="/home/user/projekty/web")
    seen = tile_resume.observe(SHELL, tile_agents.read_processes(proc.root), (), proc.root)
    assert seen == {"kind": "command", "argv": ["npm", "run", "dev"], "cwd": "/home/user/projekty/web"}


def test_a_title_set_by_the_program_is_split_into_its_words(proc):
    from ccc import tile_agents

    proc.shell(foreground=200)
    proc.add(200, "npm run dev", SHELL, ["npm run dev"], tpgid=200, cwd="/srv")
    seen = tile_resume.observe(SHELL, tile_agents.read_processes(proc.root), (), proc.root)
    assert seen["argv"] == ["npm", "run", "dev"]


def test_claude_code_is_recorded_with_its_session_and_account(proc, tmp_path):
    from ccc import tile_agents

    account = tmp_path / "work-account"
    (account / "sessions").mkdir(parents=True)
    (account / "sessions" / "300.json").write_text(json.dumps({"sessionId": "abc-123", "status": "idle"}))
    proc.shell(foreground=300)
    proc.add(300, "claude", SHELL, ["claude"], tpgid=300, cwd="/home/user/projekty/proj",
             env={"CLAUDE_CONFIG_DIR": str(account), "HOME": str(tmp_path)})
    seen = tile_resume.observe(SHELL, tile_agents.read_processes(proc.root), (), proc.root)
    assert seen == {"kind": "agent", "agent": "claude", "session": "abc-123", "config_dir": str(account),
                    "cwd": "/home/user/projekty/proj"}


def test_claude_code_without_its_session_yet_keeps_what_was_known(proc, tmp_path):
    from ccc import tile_agents

    proc.shell(foreground=300)
    proc.add(300, "claude", SHELL, ["claude"], tpgid=300, env={"HOME": str(tmp_path)})
    assert tile_resume.observe(SHELL, tile_agents.read_processes(proc.root), (), proc.root) == tile_resume.KEEP


@pytest.mark.parametrize("argv", [
    ["sudo", "pacman", "-Syu"], ["ssh", "server"], ["vim", "notes.md"], ["/usr/bin/less", "log"], ["bash"],
])
def test_programs_of_the_skip_list_and_nested_shells_are_not_recorded(proc, argv):
    from ccc import tile_agents

    proc.shell(foreground=200)
    proc.add(200, os.path.basename(argv[0]), SHELL, argv, tpgid=200)
    seen = tile_resume.observe(SHELL, tile_agents.read_processes(proc.root), tile_resume.DEFAULT_SKIP, proc.root)
    assert seen == tile_resume.SKIPPED


def test_a_command_holding_a_secret_or_too_long_is_not_recorded(proc):
    from ccc import tile_agents

    proc.shell(foreground=200)
    proc.add(200, "curl", SHELL, ["curl", "-H", "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789",
                                  "https://example.com"], tpgid=200)
    processes = tile_agents.read_processes(proc.root)
    assert tile_resume.observe(SHELL, processes, (), proc.root) == tile_resume.SKIPPED
    proc.add(200, "echo", SHELL, ["echo", "x" * 400], tpgid=200)
    assert tile_resume.observe(SHELL, tile_agents.read_processes(proc.root), (), proc.root) == tile_resume.SKIPPED


# --- the record's life -------------------------------------------------------------------

def _tick(storage, proc, running: bool = True):
    tile_resume.tick(storage, proc.root, pids={tid: SHELL for tid in [t.id for t in storage.shell_tiles()]}
                     if running else {}, now=lambda: datetime(2026, 12, 9, 12, 0))


def test_running_then_ending_normally_leaves_nothing_to_offer(storage, proc):
    tile_id = _tile(storage)
    proc.shell(foreground=200)
    proc.add(200, "npm", SHELL, ["npm", "run", "dev"], tpgid=200, cwd="/srv/web")
    _tick(storage, proc)
    record = storage.find_board_tile(tile_id).resume
    assert record["argv"] == ["npm", "run", "dev"] and record["shell"] == _identity(proc)
    proc.shell()  # Ctrl+C: back at the prompt
    _tick(storage, proc)
    assert storage.find_board_tile(tile_id).resume is None


def test_a_restart_keeps_the_record_and_the_new_shell_offers_it(storage, proc):
    tile_id = _tile(storage)
    proc.shell(foreground=200)
    proc.add(200, "npm", SHELL, ["npm", "run", "dev"], tpgid=200, cwd="/srv/web")
    _tick(storage, proc)
    _tick(storage, proc, running=False)  # tmux is gone: nothing changes
    assert storage.find_board_tile(tile_id).resume is not None
    proc.remove(200)
    proc.boot("boot-2")  # the machine restarted (the same pid may come again)
    proc.shell()
    _tick(storage, proc)  # the new shell at its prompt: the offer stays
    tile = storage.find_board_tile(tile_id)
    assert tile.resume["argv"] == ["npm", "run", "dev"]
    assert tile_resume.offered(tile, SHELL, proc.root)
    assert tile_resume.label(tile.resume) == "npm run dev"


def test_running_something_else_after_a_restart_drops_the_offer(storage, proc):
    tile_id = _tile(storage)
    storage.set_tile_resume(tile_id, {"kind": "command", "argv": ["npm", "run", "dev"], "cwd": "/srv",
                                      "shell": "old/1/1"})
    proc.shell(foreground=200)
    proc.add(200, "vim", SHELL, ["vim", "x"], tpgid=200)
    _tick(storage, proc)
    assert storage.find_board_tile(tile_id).resume is None


def test_the_offer_is_not_shown_in_the_shell_that_saw_it(storage, proc):
    tile_id = _tile(storage)
    proc.shell()
    storage.set_tile_resume(tile_id, {"kind": "command", "argv": ["make"], "shell": _identity(proc)})
    assert not tile_resume.offered(storage.find_board_tile(tile_id), SHELL, proc.root)
    assert not tile_resume.offered(storage.find_board_tile(tile_id), None, proc.root)


# --- resuming ---------------------------------------------------------------------------------

def test_the_line_typed_for_a_command_goes_to_its_folder_quoted():
    line = tile_resume.command({"kind": "command", "argv": ["npm", "run", "dev", "--", "--port=5173"],
                                "cwd": "/home/user/my projekty"})
    assert line == "cd '/home/user/my projekty' && npm run dev -- --port=5173"


def test_the_line_typed_for_claude_resumes_its_session_under_its_account():
    line = tile_resume.command({"kind": "agent", "agent": "claude", "session": "abc-123",
                                "config_dir": "/home/user/.claude-work", "cwd": "/srv"})
    assert line == "cd /srv && CLAUDE_CONFIG_DIR=/home/user/.claude-work claude --resume abc-123"
    assert tile_resume.command({"kind": "agent", "session": "s", "config_dir": None}, "/x") == \
        "cd /x && claude --resume s"


def test_resume_types_the_line_and_ends_the_offer(storage, proc, monkeypatch):
    tile_id = _tile(storage)
    storage.set_tile_resume(tile_id, {"kind": "command", "argv": ["make", "watch"], "cwd": "/srv",
                                      "shell": "old/1/1"})
    proc.shell()
    typed = []
    monkeypatch.setattr(managed_sessions, "shell_pids", lambda: {tile_id: SHELL})
    monkeypatch.setattr(managed_sessions, "type_in_shell", lambda t, line: typed.append((t, line)) or True)
    tile_resume.resume(storage, tile_id, proc.root)
    assert typed == [(tile_id, "cd /srv && make watch")]
    assert not tile_resume.offered(storage.find_board_tile(tile_id), SHELL, proc.root)


def test_resume_refuses_while_something_runs_in_the_tile(storage, proc, monkeypatch):
    tile_id = _tile(storage)
    storage.set_tile_resume(tile_id, {"kind": "command", "argv": ["make"], "shell": "old/1/1"})
    proc.shell(foreground=200)
    proc.add(200, "top", SHELL, ["top"], tpgid=200)
    monkeypatch.setattr(managed_sessions, "shell_pids", lambda: {tile_id: SHELL})
    monkeypatch.setattr(managed_sessions, "type_in_shell", lambda t, line: pytest.fail("typed into a program"))
    with pytest.raises(tile_resume.ResumeError):
        tile_resume.resume(storage, tile_id, proc.root)


def test_dismiss_forgets_it(storage):
    tile_id = _tile(storage)
    storage.set_tile_resume(tile_id, {"kind": "command", "argv": ["make"], "shell": "old/1/1"})
    tile_resume.dismiss(storage, tile_id)
    assert storage.find_board_tile(tile_id).resume is None


# --- the screen (opt-in) -------------------------------------------------------------------

def test_the_screen_is_not_kept_unless_turned_on(storage, monkeypatch):
    tile_id = _tile(storage)
    monkeypatch.setattr(managed_sessions, "capture_shell", lambda t, lines=0: pytest.fail("captured while off"))
    tile_resume.save_histories(storage, pids={tile_id: SHELL})
    assert not tile_resume.history_file(tile_id).exists()


def test_the_screen_is_kept_private_and_redacted_and_goes_when_turned_off(storage, monkeypatch):
    tile_id = _tile(storage)
    storage.set_setting(tile_resume.HISTORY_KEY, "200")
    asked = []

    def capture(t, lines=0):
        asked.append(lines)
        return "$ make\nbuilt\n$ export TOKEN=ghp_abcdefghijklmnopqrstuvwxyz0123456789\n"

    monkeypatch.setattr(managed_sessions, "capture_shell", capture)
    tile_resume.save_histories(storage, pids={tile_id: SHELL})
    path = tile_resume.history_file(tile_id)
    text = path.read_text()
    assert asked == [200]
    assert "built" in text and "ghp_abcdefghijklmnopqrstuvwxyz0123456789" not in text
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    storage.set_setting(tile_resume.HISTORY_KEY, "")
    tile_resume.save_histories(storage, pids={tile_id: SHELL})
    assert not path.exists()


def test_a_new_shell_prints_the_saved_screen_before_its_prompt(tmp_path, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/zsh")
    assert managed_sessions.shell_command(7) == ["env", "CCC_TILE=7", "/bin/zsh"]
    path = tile_resume.history_file(7)
    path.parent.mkdir(parents=True)
    path.write_text("old output\n")
    command = managed_sessions.shell_command(7)
    assert command[:4] == ["env", "CCC_TILE=7", "/bin/sh", "-c"] and command[6] == str(path)
    assert command[-1] == "/bin/zsh" and command[7].startswith("restored from ")


def test_the_saved_screen_goes_with_the_tile(monkeypatch):
    path = tile_resume.history_file(8)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x")
    monkeypatch.setattr(managed_sessions, "_tmux", lambda *args, **kw: None)
    managed_sessions.end_shell(8)
    assert not path.exists()
