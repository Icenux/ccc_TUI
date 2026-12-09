"""The state of an agent run by hand in a board's shell tile (#410): processes
from a fake /proc, Claude Code's own sessions file, the screen's dialogs."""
import json

import pytest

from ccc import tile_agents
from ccc.tile_agents import BLOCKED, DONE, IDLE, UNKNOWN, WORKING, AgentState, TileStates

RULE = "─" * 60

# Screens as Claude Code draws them (its 2.1 versions), trimmed to their bottom.
TRUST = f"""{RULE}
 Accessing workspace:
 /home/user/projekty/proj
 Quick safety check: Is this a project you created or one you trust? (Like your own code, a well-known open source
 project, or work from your team). If not, take a moment to review what's in this folder first.
 Claude Code'll be able to read, edit, and execute files here.
 Security guide
 ❯ No, exit
   Yes, I trust this folder
 Enter to confirm · Esc to cancel
"""

APPROVAL = f"""❯ Create hello.txt
  Creating empty file hello.txt
  ⎿  $ touch hello.txt
{RULE}
 Bash command
 Create empty file hello.txt
 touch hello.txt
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to /home/user/projekty/proj from this project
   3. No
 Esc to cancel · Tab to amend
"""

EDIT = f"""{RULE}
 Edit file
 src/app.py
 Do you want to make this edit to app.py?
 ❯ 1. Yes
   2. Yes, allow all edits during this session (shift+tab)
   3. No, and tell Claude what to do differently (esc)
"""

QUESTION = f"""❯ Ask me which colour
{RULE}
 ☐ Colour
Which colour do you pick?
❯ 1. Red
     Pick red
  2. Blue
     Pick blue
  3. Type something.
{RULE}
  4. Chat about this
Enter to select · ↑/↓ to navigate · Esc to cancel
"""

# Waiting for a prompt: the prompt line has ❯ too, but no dialog under it.
PROMPT = f"""● Done. Created hello.txt.
{RULE}
❯ Try "create a util logging.py that…"
{RULE}
  Haiku 5.5
  /home/user/projekty/proj
  ⏸ manual mode on
"""

# An old answered dialog scrolled up, a busy Claude under it.
WORKING_SCREEN = "\n".join([*APPROVAL.splitlines(), *["  ⎿  output line"] * 30,
                            "✻ Thinking… (esc to interrupt)", RULE, "❯ ", RULE, "  ⏸ manual mode on"])


@pytest.mark.parametrize("screen, rule", [
    (TRUST, "screen: dialog"),
    (APPROVAL, "screen: approval"),
    (EDIT, "screen: approval"),
    (QUESTION, "screen: question"),
    (PROMPT, None),
    (WORKING_SCREEN, None),
    ("", None),
])
def test_dialogs_that_wait_for_you(screen, rule):
    assert tile_agents.waiting_dialog(screen) == rule


# --- a fake /proc ------------------------------------------------------------------

class FakeProc:
    def __init__(self, root):
        self.root = root
        root.mkdir(exist_ok=True)

    def add(self, pid, ppid, comm, argv=(), env=None):
        d = self.root / str(pid)
        d.mkdir()
        (d / "stat").write_text(f"{pid} ({comm}) S {ppid} {pid} {pid} 0 -1 4194560 100 0")
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in (argv or (comm,))) + b"\0")
        (d / "environ").write_bytes(b"\0".join(f"{k}={v}".encode() for k, v in (env or {}).items()))
        return pid


@pytest.fixture
def proc(tmp_path):
    return FakeProc(tmp_path / "proc")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home" / ".claude" / "sessions").mkdir(parents=True)
    return tmp_path / "home"


def report(config, pid, status, session="s-1"):
    (config / "sessions" / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": session, "status": status}))


def detect(proc, shell, screen=""):
    return tile_agents.detect(shell, lambda: screen, proc=proc.root)


def test_names_with_spaces_and_parentheses(proc):
    proc.add(10, 1, "zsh")
    proc.add(11, 10, "a (b) c")
    found = tile_agents.read_processes(proc.root)
    assert found[11].comm == "a (b) c" and found[11].ppid == 10


def test_only_a_shell_is_no_agent(proc, home):
    proc.add(10, 1, "zsh")
    proc.add(11, 10, "vim")
    assert detect(proc, 10) is None


@pytest.mark.parametrize("status, state", [
    ("busy", WORKING), ("waiting", BLOCKED), ("idle", IDLE), ("shell", IDLE), ("strange", UNKNOWN),
])
def test_claude_code_says_itself(proc, home, monkeypatch, status, state):
    monkeypatch.setattr(tile_agents, "_turn_finished", lambda session: False)
    proc.add(10, 1, "zsh")
    proc.add(20, 10, "claude")
    report(home / ".claude", 20, status)
    assert detect(proc, 10).state == state
    assert detect(proc, 10).agent == "claude"


def test_busy_with_the_turn_over_is_idle(proc, home, monkeypatch):
    # Only a background shell / monitor still runs: the prompt is done.
    monkeypatch.setattr(tile_agents, "_turn_finished", lambda session: session == "s-1")
    proc.add(10, 1, "zsh")
    proc.add(20, 10, "claude")
    report(home / ".claude", 20, "busy")
    assert detect(proc, 10) == AgentState("claude", IDLE, "sessions: busy, turn ended")


def test_a_dialog_on_the_screen_blocks_whatever_the_file_says(proc, home, monkeypatch):
    monkeypatch.setattr(tile_agents, "_turn_finished", lambda session: False)
    proc.add(10, 1, "zsh")
    proc.add(20, 10, "claude")
    report(home / ".claude", 20, "busy")
    assert detect(proc, 10, APPROVAL) == AgentState("claude", BLOCKED, "screen: approval")


def test_the_trust_dialog_comes_before_the_sessions_file(proc, home):
    proc.add(10, 1, "zsh")
    proc.add(20, 10, "claude")
    assert detect(proc, 10, TRUST).state == BLOCKED
    assert detect(proc, 10, "").state == UNKNOWN  # starting: no file, nothing on screen yet


def test_waiting_in_the_file_needs_no_screen(proc, home):
    proc.add(10, 1, "zsh")
    proc.add(20, 10, "claude")
    report(home / ".claude", 20, "waiting")

    def screen():
        raise AssertionError("the screen isn't read")

    assert tile_agents.detect(10, screen, proc=proc.root).state == BLOCKED


def test_an_account_of_its_own(proc, home, tmp_path):
    # CLAUDE_CONFIG_DIR of the process (ccc's accounts): its sessions folder, not ~/.claude.
    config = tmp_path / "work-account"
    (config / "sessions").mkdir(parents=True)
    proc.add(10, 1, "bash")
    proc.add(20, 10, "claude", env={"CLAUDE_CONFIG_DIR": str(config)})
    report(config, 20, "waiting")
    report(home / ".claude", 20, "idle")
    assert detect(proc, 10).state == BLOCKED


def test_the_home_of_the_process_not_of_ccc(proc, home, tmp_path):
    other = tmp_path / "other-home"
    (other / ".claude" / "sessions").mkdir(parents=True)
    proc.add(10, 1, "bash")
    proc.add(20, 10, "claude", env={"HOME": str(other)})
    report(other / ".claude", 20, "waiting")
    assert detect(proc, 10).state == BLOCKED


def test_claude_code_run_by_node(proc, home):
    proc.add(10, 1, "bash")
    proc.add(20, 10, "node", argv=("node", "/usr/lib/node_modules/@anthropic-ai/claude-code/cli.js"))
    report(home / ".claude", 20, "idle")
    assert detect(proc, 10).state == IDLE


def test_other_node_programs_are_no_agent(proc, home):
    proc.add(10, 1, "bash")
    proc.add(20, 10, "node", argv=("node", "server.js"))
    assert detect(proc, 10) is None


def test_the_closest_claude_counts(proc, home):
    # Claude Code started another claude in its Bash tool: the tile's agent is the outer one.
    proc.add(10, 1, "zsh")
    proc.add(20, 10, "claude")
    proc.add(30, 20, "bash")
    proc.add(40, 30, "claude")
    report(home / ".claude", 20, "busy")
    report(home / ".claude", 40, "idle")
    assert detect(proc, 10).rule.startswith("sessions: busy")


def test_another_tiles_claude_does_not_count(proc, home):
    proc.add(10, 1, "zsh")
    proc.add(11, 1, "zsh")
    proc.add(20, 11, "claude")
    assert detect(proc, 10) is None


def test_a_vanished_process_is_skipped(proc):
    proc.add(10, 1, "zsh")
    (proc.root / "99").mkdir()  # ended between listing and reading: no stat
    assert 99 not in tile_agents.read_processes(proc.root)


# --- done: finished while you weren't in the tile ------------------------------------

def state(name):
    return AgentState("claude", name, "test")


def test_finished_elsewhere_is_done_until_you_go_into_the_tile():
    states = TileStates()
    assert states.update(1, state(WORKING), active=False).state == WORKING
    assert states.update(1, state(IDLE), active=False).state == DONE
    assert states.update(1, state(IDLE), active=False).state == DONE  # still not seen
    assert states.update(1, state(IDLE), active=True).state == IDLE
    assert states.update(1, state(IDLE), active=False).state == IDLE


def test_finished_while_you_are_in_the_tile_is_idle():
    states = TileStates()
    states.update(1, state(WORKING), active=True)
    assert states.update(1, state(IDLE), active=True).state == IDLE


def test_idle_from_the_start_is_not_done():
    assert TileStates().update(1, state(IDLE), active=False).state == IDLE


def test_the_agent_gone_forgets_the_tile():
    states = TileStates()
    states.update(1, state(WORKING), active=False)
    states.update(1, state(IDLE), active=False)
    assert states.update(1, None, active=False) is None
    assert states.update(1, state(IDLE), active=False).state == IDLE
