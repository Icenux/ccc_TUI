"""What an agent the user runs by hand in a board's shell tile is doing
(#410): working, blocked (waits for you), idle, or unknown — None when only
the shell runs there. Shown in the tile's title row (tui.board).

A detector per agent (DETECTORS); the first that finds its agent among the
processes under the tile's shell decides. Claude Code:

1. the process: `claude` (the native build) or node running Claude Code's
   cli.js, the closest one under the shell (a `claude` that Claude Code itself
   started in its Bash tool is further down and doesn't count);
2. what it writes about itself, `<config dir>/sessions/<pid>.json`
   (CLAUDE_CONFIG_DIR of the process — an account of its own — or the
   process's own ~/.claude): "busy" working, "waiting" for your answer (a tool's approval,
   a question), "idle"; "busy" whose turn already ended (only something in
   the background runs, see session_discovery.turn_finished) is idle;
3. unless the file says "waiting", the bottom of the screen (SCREEN_RULES):
   a dialog that waits for you is "blocked" whatever else the file says —
   the folder-trust dialog comes before the file exists at all.

Above all of these, when `ccc integration install claude` added Claude
Code's hooks (opt-in, tile_hooks): the tile's last hook event, while it is
fresh — newer than the sessions file, same session (tile_hooks.fresh).

"done" (finished while you weren't in the tile) isn't the agent's state but
whether you have seen it: tui.board decides that (TileStates)."""
from __future__ import annotations

import json
import os
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

WORKING, BLOCKED, DONE, IDLE, UNKNOWN = "working", "blocked", "done", "idle", "unknown"

PROC = Path("/proc")
# How far under the shell an agent is looked for (shell → claude is 1, a wrapper script in between 2 …).
MAX_DEPTH = 4
# Only the bottom of the screen counts: the scrollback above may hold an old, answered dialog.
SCREEN_LINES = 20


@dataclass(frozen=True)
class AgentState:
    agent: str  # its short name, shown in the title ("claude")
    state: str  # WORKING / BLOCKED / IDLE / UNKNOWN
    rule: str  # what decided it (the log, a later `explain`)


@dataclass(frozen=True)
class Process:
    pid: int
    ppid: int
    comm: str


class Detector(Protocol):
    name: str

    def owns(self, process: Process, proc: Path) -> bool: ...

    def state(self, process: Process, proc: Path, screen: Callable[[], str],
              hook: dict | None = None) -> AgentState: ...


# --- processes -------------------------------------------------------------------

def read_processes(proc: Path = PROC) -> dict[int, Process]:
    """Every process: pid, parent, name (/proc/<pid>/stat; the name may hold
    spaces and parentheses, so it is what lies between the first "(" and the last ")")."""
    found: dict[int, Process] = {}
    try:
        entries = list(proc.iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(errors="replace")
        except OSError:
            continue  # ended meanwhile
        head, _sep, rest = stat.rpartition(")")
        fields = rest.split()
        if not _sep or len(fields) < 2 or "(" not in head:
            continue
        try:
            found[int(entry.name)] = Process(int(entry.name), int(fields[1]), head.partition("(")[2])
        except ValueError:
            continue
    return found


def descendants(processes: dict[int, Process], root: int, max_depth: int = MAX_DEPTH) -> list[Process]:
    """The processes under `root`, the closest first (breadth first), at most `max_depth` levels down."""
    children: dict[int, list[Process]] = {}
    for process in processes.values():
        children.setdefault(process.ppid, []).append(process)
    found: list[Process] = []
    queue = deque([(root, 0)])
    while queue:
        pid, depth = queue.popleft()
        if depth >= max_depth:
            continue
        for child in sorted(children.get(pid, []), key=lambda p: p.pid):
            found.append(child)
            queue.append((child.pid, depth + 1))
    return found


def _cmdline(proc: Path, pid: int) -> list[str]:
    try:
        raw = (proc / str(pid) / "cmdline").read_bytes()
    except OSError:
        return []
    return [part.decode(errors="replace") for part in raw.split(b"\0") if part]


def _environ(proc: Path, pid: int) -> dict[str, str]:
    try:
        raw = (proc / str(pid) / "environ").read_bytes()
    except OSError:
        return {}
    env = {}
    for part in raw.split(b"\0"):
        key, sep, value = part.decode(errors="replace").partition("=")
        if sep:
            env[key] = value
    return env


# --- the screen --------------------------------------------------------------------

# (rule, test on the screen's bottom lines): a dialog of the agent that waits for you.
_CHOICE = re.compile(r"^\s*❯\s*\d+\.\s")


def _permission(lines: list[str]) -> bool:
    """A tool's approval: "Do you want to …?" (proceed, make this edit to …, allow …), its numbered choices under it."""
    asked = [i for i, line in enumerate(lines) if "Do you want to " in line and line.rstrip().endswith("?")]
    return bool(asked) and any(_CHOICE.match(line) for line in lines[asked[-1]:])


def _question(lines: list[str]) -> bool:
    """A question with choices (AskUserQuestion, plan mode's "Would you like to proceed?")."""
    return any("Enter to select" in line for line in lines[-3:]) and any(_CHOICE.match(line) for line in lines)


def _dialog(lines: list[str]) -> bool:
    """Any other dialog that waits for a choice: "Esc to cancel" at the very bottom and its cursor (❯) on a
    choice — the folder-trust dialog. The prompt line (❯ and what you type) has no "Esc to cancel" under it."""
    if not any("Esc to cancel" in line for line in lines[-2:]):
        return False
    return any(line.lstrip().startswith("❯ ") for line in lines[:-1])


SCREEN_RULES: tuple[tuple[str, Callable[[list[str]], bool]], ...] = (
    ("screen: approval", _permission),
    ("screen: question", _question),
    ("screen: dialog", _dialog),
)


def bottom_lines(screen: str, count: int = SCREEN_LINES) -> list[str]:
    lines = [line for line in screen.splitlines() if line.strip()]
    return lines[-count:]


def waiting_dialog(screen: str) -> str | None:
    """The rule whose dialog is on the screen's bottom, None without one."""
    lines = bottom_lines(screen)
    for rule, test in SCREEN_RULES:
        if lines and test(lines):
            return rule
    return None


# --- Claude Code -----------------------------------------------------------------

class ClaudeCode:
    name = "claude"

    def owns(self, process: Process, proc: Path) -> bool:
        if process.comm == "claude":
            return True
        if process.comm not in ("node", "bun"):
            return False
        args = _cmdline(proc, process.pid)
        return any(arg.endswith(("claude-code/cli.js", "/bin/claude")) or os.path.basename(arg) == "claude"
                   for arg in args[1:3])

    def config_dir(self, process: Process, proc: Path) -> Path:
        """Where this Claude Code keeps its sessions: its CLAUDE_CONFIG_DIR, else its own HOME's .claude."""
        env = _environ(proc, process.pid)
        if env.get("CLAUDE_CONFIG_DIR"):
            return Path(env["CLAUDE_CONFIG_DIR"]).expanduser()
        return Path(env.get("HOME") or Path.home()) / ".claude"

    def own_report(self, process: Process, proc: Path) -> dict | None:
        return self._report(process, proc)[0]

    def _report(self, process: Process, proc: Path) -> tuple[dict | None, float | None]:
        """The sessions file's JSON and when it was written (None, None when there's none)."""
        path = self.config_dir(process, proc) / "sessions" / f"{process.pid}.json"
        try:
            written = path.stat().st_mtime
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            return None, None
        return (data, written) if isinstance(data, dict) else (None, None)

    def state(self, process: Process, proc: Path, screen: Callable[[], str],
              hook: dict | None = None) -> AgentState:
        report, written = self._report(process, proc)
        status = report.get("status") if report is not None else None
        session_id = report.get("sessionId") if report is not None else None
        from ccc import tile_hooks

        if tile_hooks.fresh(hook, session_id if isinstance(session_id, str) else None, written):
            found = {tile_hooks.WORKING: WORKING, tile_hooks.BLOCKED: BLOCKED, tile_hooks.IDLE: IDLE}[hook["state"]]
            return AgentState(self.name, found, f"hook: {hook.get('event')}")
        if status == "waiting":
            return AgentState(self.name, BLOCKED, "sessions: waiting")
        dialog = waiting_dialog(screen())  # only read when the file doesn't already say so
        if dialog is not None:
            return AgentState(self.name, BLOCKED, dialog)
        if report is None:
            return AgentState(self.name, UNKNOWN, "no sessions file")
        if status == "idle":
            return AgentState(self.name, IDLE, "sessions: idle")
        if status == "shell":
            return AgentState(self.name, IDLE, "sessions: shell (only the background runs)")
        if status == "busy":
            session_id = report.get("sessionId")
            if isinstance(session_id, str) and _turn_finished(session_id):
                return AgentState(self.name, IDLE, "sessions: busy, turn ended")
            return AgentState(self.name, WORKING, "sessions: busy")
        return AgentState(self.name, UNKNOWN, f"sessions: {status!r}")


def _turn_finished(session_id: str) -> bool:
    from ccc.session_discovery import turn_finished

    return turn_finished(session_id)


DETECTORS: tuple[Detector, ...] = (ClaudeCode(),)


def detect(shell_pid: int, screen: Callable[[], str], processes: dict[int, Process] | None = None,
           proc: Path = PROC, tile_id: int | None = None) -> AgentState | None:
    """The state of the agent under the tile's shell (`shell_pid`); None when none of DETECTORS' agents runs
    there. `screen` gives the tile's screen — called only when an agent is found. With `tile_id`, the
    tile's last hook event (tile_hooks) is the first source while it is fresh."""
    processes = read_processes(proc) if processes is None else processes
    for process in descendants(processes, shell_pid):
        for detector in DETECTORS:
            if detector.owns(process, proc):
                hook = None
                if tile_id is not None:
                    from ccc import tile_hooks

                    hook = tile_hooks.read(tile_id)
                return detector.state(process, proc, screen, hook)
    return None


class TileStates:
    """A tile's state as the title shows it: an agent that stopped working while its tile wasn't the one
    you are in is DONE until you go into the tile; then IDLE. Kept per tile id for the TUI's life."""

    def __init__(self) -> None:
        self._last: dict[int, str] = {}
        self._unseen: set[int] = set()

    def update(self, tile_id: int, found: AgentState | None, active: bool) -> AgentState | None:
        state = found.state if found is not None else None
        previous = self._last.get(tile_id)
        if state is None:
            self._last.pop(tile_id, None)
            self._unseen.discard(tile_id)
            return None
        self._last[tile_id] = state
        if active or state in (WORKING, BLOCKED):
            self._unseen.discard(tile_id)
        elif previous in (WORKING, BLOCKED) and state == IDLE:
            self._unseen.add(tile_id)
        if state == IDLE and tile_id in self._unseen:
            return AgentState(found.agent, DONE, found.rule)
        return found
