"""Agents that drive ccc from the command line (#411): `ccc conversation …` and `ccc tile …` called by
Claude Code itself — who is calling, what it may do, the record of what it did.

Who calls is read from the process tree, never from the environment (an agent can change its environment,
not its ancestors): the closest Claude Code above this process (tile_agents.ClaudeCode), its session
(`<config dir>/sessions/<pid>.json`, else `--resume` / `--session-id` on its command line) and the ccc
conversation with that session. No Claude Code above: a person (a terminal, a script) — no limits.

An agent may start conversations only:
- with at most its own permissions (RANKS: plan < manual / don't ask < accept edits < auto < bypass);
- AGENT_DEPTH deep at most (a conversation an agent started is 1 deep, one that one started 2 …);
- AGENT_PER_HOUR conversations an hour at most, of all agents together.
It may not wait for itself (it would never get to answer)."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from ccc import tile_agents
from ccc.i18n import _

# Exit codes of every `ccc conversation` / `ccc tile` command.
OK, WRONG, TIMEOUT, CANT, FORBIDDEN = 0, 1, 2, 3, 4

HINT_KEY = "agent_cli_hint"  # "off": conversations aren't told about these commands
DEPTH_KEY = "agent_max_depth"
PER_HOUR_KEY = "agent_max_per_hour"
DEFAULT_DEPTH = 2
DEFAULT_PER_HOUR = 10

# The permission modes of launch_options by how much they let Claude do without asking.
MODES = {  # --mode of `ccc conversation new` → launch_options key
    "plan": "perm_plan",
    "manual": "perm_manual",
    "dont-ask": "perm_dont_ask",
    "accept-edits": "perm_accept_edits",
    "auto": "perm_auto",
    "bypass": "perm_skip",
}
RANKS = {"perm_plan": 0, "perm_manual": 1, "perm_dont_ask": 1, "perm_accept_edits": 2, "perm_auto": 3,
         "perm_skip": 4}
_PERMISSION_MODES = {"plan": "perm_plan", "default": "perm_manual", "manual": "perm_manual",
                     "dontAsk": "perm_dont_ask", "acceptEdits": "perm_accept_edits", "auto": "perm_auto",
                     "bypassPermissions": "perm_skip"}
# How far up the tree Claude Code is looked for (ccc → bash → claude is 2; scripts in between add more).
MAX_ANCESTORS = 32


class Forbidden(Exception):
    """The calling agent may not do this: exit code FORBIDDEN, the message says why."""


def mode_of(flags: list[str] | None) -> str:
    """The permission mode (a launch_options key) Claude Code runs with under these flags. None is a
    conversation from before launch flags: it skips every check."""
    if flags is None or "--dangerously-skip-permissions" in flags:
        return "perm_skip"
    if "--permission-mode" in flags[:-1]:
        return _PERMISSION_MODES.get(flags[flags.index("--permission-mode") + 1], "perm_manual")
    return "perm_manual"


def mode_name(key: str) -> str:
    """The --mode word of a launch_options key."""
    return next((name for name, value in MODES.items() if value == key), "manual")


@dataclass(frozen=True)
class Caller:
    agent: bool  # a Claude Code above this process
    pid: int | None = None
    session_id: str | None = None
    queue_id: int | None = None  # the ccc conversation it is
    mode: str = "perm_skip"  # its permissions (a launch_options key)
    depth: int = 0  # how many agents deep its conversation is

    def describe(self, storage=None) -> str:
        if not self.agent:
            return _("you")
        if self.queue_id is not None and storage is not None:
            queue = storage.find_queue(self.queue_id)
            if queue is not None:
                return _("conversation {id} “{name}”").format(id=queue.id, name=queue.name)
        return _("Claude Code {pid}").format(pid=self.pid)


PERSON = Caller(agent=False)


def _session_from_args(args: list[str]) -> str | None:
    for flag in ("--resume", "--session-id", "-r"):
        if flag in args[:-1]:
            return args[args.index(flag) + 1]
    return None


def find(storage) -> Caller:
    """Who runs this command (see the module)."""
    return identify(storage)


def identify(storage, pid: int | None = None, proc: Path = tile_agents.PROC) -> Caller:
    """Who runs process `pid` (this one by default)."""
    processes = tile_agents.read_processes(proc)
    current = processes.get(os.getpid() if pid is None else pid)
    detector = tile_agents.ClaudeCode()
    seen: set[int] = set()
    for _step in range(MAX_ANCESTORS):
        if current is None or current.ppid in seen or current.ppid <= 1:
            return PERSON
        seen.add(current.pid)
        current = processes.get(current.ppid)
        if current is None or not detector.owns(current, proc):
            continue
        args = tile_agents._cmdline(proc, current.pid)
        report = detector.own_report(current, proc) or {}
        session = report.get("sessionId") if isinstance(report.get("sessionId"), str) else None
        session = session or _session_from_args(args)
        queue = storage.get_queue_by_session_id(session) if session else None
        if queue is not None:
            return Caller(True, current.pid, session, queue.id, mode_of(queue.launch_flags), queue.agent_depth)
        return Caller(True, current.pid, session, None, mode_of(args[1:]))
    return PERSON


def check_new(storage, caller: Caller, mode: str, now: datetime | None = None) -> None:
    """May the caller start a conversation with these permissions? Forbidden says why not."""
    if not caller.agent:
        return
    if RANKS.get(mode, 4) > RANKS.get(caller.mode, 0):
        raise Forbidden(_("A conversation you start can't have more permissions than yours ({mode}).").format(
            mode=mode_name(caller.mode)))
    depth = max_depth(storage)
    if caller.depth + 1 > depth:
        raise Forbidden(_("Agents may start conversations only {n} deep (ccc config agent-depth).").format(n=depth))
    per_hour = max_per_hour(storage)
    since = (now or datetime.now()) - timedelta(hours=1)
    if storage.count_agent_calls("new", since) >= per_hour:
        raise Forbidden(_("Agents started {n} conversations in the last hour already (ccc config agent-per-hour)."
                          ).format(n=per_hour))


def check_not_self(caller: Caller, queue_id: int) -> None:
    if caller.agent and caller.queue_id == queue_id:
        raise Forbidden(_("A conversation can't wait for itself — it would never get to answer."))


def record(storage, caller: Caller, action: str, queue_id: int | None = None, tile_id: int | None = None,
           detail: str = "") -> None:
    """Keep what an agent did (a person's commands aren't recorded)."""
    if caller.agent:
        storage.add_agent_call(caller.queue_id, caller.describe(storage), action, queue_id, tile_id, detail)


def _number(storage, key: str, default: int) -> int:
    raw = (storage.get_setting(key) or "").strip()
    return int(raw) if raw.isdigit() else default


def max_depth(storage) -> int:
    return _number(storage, DEPTH_KEY, DEFAULT_DEPTH)


def max_per_hour(storage) -> int:
    return _number(storage, PER_HOUR_KEY, DEFAULT_PER_HOUR)


def hint_on(storage) -> bool:
    return (storage.get_setting(HINT_KEY) or "").strip().lower() != "off"


def ccc_command() -> str:
    """How an agent calls ccc: the ccc next to this Python when it's there (a checkout's virtualenv isn't
    always on PATH)."""
    own = Path(sys.executable).with_name("ccc")
    return str(own) if own.exists() else "ccc"


HINT = ("You run inside ccc, a manager of Claude Code conversations. From the shell you can drive other ccc "
        "conversations and board tiles: `{ccc} conversation list|state|send|wait|read|new` and "
        "`{ccc} tile list|new|run|read|wait-output|wait` (all take --json). Read `{ccc} agent-guide` before "
        "you use them. A conversation you start can't have more permissions than yours.")


def hint_flags(storage) -> list[str]:
    """What conversations of ccc are started with so their Claude knows of these commands (off in Settings)."""
    if not hint_on(storage):
        return []
    return ["--append-system-prompt", HINT.format(ccc=ccc_command())]
