"""What ran in a board's shell tile, offered again after a restart (#412).

A shell tile is a tmux session on the ccc-sessions server ("sh<tile id>",
managed_sessions.ensure_shell). It survives ccc restarting, not the machine
(or the tmux server) restarting: then the board opens with a fresh shell in
the tile's folder, and what ran there is gone. So the daemon looks at every
shell tile now and then (tick) and keeps, with the tile, what runs in its
foreground:

- Claude Code (tile_agents.ClaudeCode): its session, folder and account
  (CLAUDE_CONFIG_DIR) — offered as `claude --resume <session>`;
- any other command: its argv and folder — offered as the same command;
- the shell at its prompt: nothing (what ran has ended normally).

A record also says which shell saw it (`shell`: boot, pid and start time).
A tile whose shell is not that one any more was started again: its record
is an offer (↻ in the tile's title) — nothing starts by itself. It stays
while the new shell sits at its prompt, and goes when you resume it, dismiss
it, or run something else in the tile.

Not recorded: commands longer than MAX_COMMAND, ones that look like they hold
a secret (ccc.redact), and the programs of the skip list (sudo, ssh, editors,
pagers…; SKIP_KEY).

The tile's screen (opt-in, HISTORY_KEY): the daemon keeps its last lines in
a file only you can read (redacted); a shell started again prints it before
its prompt (managed_sessions.ensure_shell)."""
from __future__ import annotations

import os
import shlex
from datetime import datetime
from pathlib import Path

from ccc import tile_agents
from ccc.redact import redact

PROC = tile_agents.PROC
TICK_SECONDS = 10.0
HISTORY_SECONDS = 30.0

AGENT = "agent"
COMMAND = "command"

MAX_COMMAND = 300  # characters of the command line; a longer one isn't offered
SKIP_KEY = "tile_resume_skip"  # settings: the programs never recorded, comma separated ("" = the defaults)
DEFAULT_SKIP = (
    "sudo", "su", "doas", "pkexec", "run0", "ssh", "mosh", "sftp", "scp", "telnet",
    "vi", "vim", "nvim", "nano", "emacs", "micro", "hx", "helix", "kak", "joe", "mcedit",
    "less", "more", "most", "man", "info", "top", "htop", "btop", "passwd", "gpg", "pass", "rbw",
    "tmux", "screen", "ccc",
)
# A shell started in the tile's shell is a prompt too, not a command to run again.
SHELLS = frozenset({"sh", "bash", "zsh", "fish", "dash", "ksh", "mksh", "tcsh", "csh", "nu", "elvish", "xonsh"})

HISTORY_KEY = "tile_history_lines"  # settings: lines of the screen kept ("" / "0" = off, the default)
HISTORY_DEFAULT_LINES = 1000
HISTORY_CHOICES = (200, 1000, 5000)

# observe(): something runs that isn't recorded / can't be told yet.
SKIPPED = "skipped"
KEEP = "keep"


# --- settings ------------------------------------------------------------------------

def skip_list(storage) -> tuple[str, ...]:
    value = (storage.get_setting(SKIP_KEY) or "").strip()
    if not value:
        return DEFAULT_SKIP
    return tuple(part.strip() for part in value.replace("\n", ",").split(",") if part.strip())


def history_lines(storage) -> int:
    """Lines of a tile's screen kept for a restart; 0: off."""
    value = (storage.get_setting(HISTORY_KEY) or "").strip()
    return int(value) if value.isdigit() else 0


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(base) / "ccc" / "tiles"


def history_file(tile_id: int) -> Path:
    return state_dir() / f"{tile_id}.txt"


# --- processes -----------------------------------------------------------------------

def _stat(proc: Path, pid: int) -> list[str] | None:
    """/proc/<pid>/stat from field 3 on (its name, the 2nd, may hold spaces)."""
    try:
        text = (proc / str(pid) / "stat").read_text(errors="replace")
    except OSError:
        return None
    _head, sep, rest = text.rpartition(")")
    fields = rest.split()
    return fields if sep and len(fields) >= 20 else None


def shell_identity(pid: int, proc: Path = PROC) -> str | None:
    """Which shell this is, also across a reboot (pids come again): boot, pid, start time."""
    fields = _stat(proc, pid)
    if fields is None:
        return None
    try:
        boot = (proc / "sys" / "kernel" / "random" / "boot_id").read_text().strip()
    except OSError:
        boot = ""
    return f"{boot}/{pid}/{fields[19]}"


def foreground(shell_pid: int, proc: Path = PROC) -> int | None:
    """The leader of what runs in the foreground of the shell's terminal; None: the shell itself (its prompt)."""
    fields = _stat(proc, shell_pid)
    if fields is None:
        return None
    try:
        group, tpgid = int(fields[2]), int(fields[5])
    except ValueError:
        return None
    if tpgid <= 0 or tpgid == group or tpgid == shell_pid:
        return None
    return tpgid


def _cwd(proc: Path, pid: int) -> str | None:
    try:
        return os.readlink(proc / str(pid) / "cwd")
    except OSError:
        return None


def _argv(proc: Path, pid: int) -> list[str]:
    argv = tile_agents._cmdline(proc, pid)
    # A program that set its own title (node's npm, `process.title`) has it as one argument with spaces.
    if len(argv) == 1 and " " in argv[0] and not os.path.exists(argv[0]):
        argv = argv[0].split()
    return argv


def observe(shell_pid: int, processes: dict[int, tile_agents.Process], skip: tuple[str, ...],
            proc: Path = PROC) -> dict | str | None:
    """What runs in the shell's foreground: a record (without `shell`), None (its prompt), SKIPPED (something
    not recorded) or KEEP (can't be told yet: ended meanwhile, Claude Code without its session yet)."""
    leader = foreground(shell_pid, proc)
    if leader is None:
        return None
    process = processes.get(leader)
    if process is None:
        return KEEP
    claude = tile_agents.ClaudeCode()
    for candidate in (process, *tile_agents.descendants(processes, leader, max_depth=3)):
        if claude.owns(candidate, proc):
            report = claude.own_report(candidate, proc) or {}
            session = report.get("sessionId")
            if not isinstance(session, str) or not session:
                return KEEP
            config_dir = tile_agents._environ(proc, candidate.pid).get("CLAUDE_CONFIG_DIR") or None
            return {"kind": AGENT, "agent": claude.name, "session": session, "config_dir": config_dir,
                    "cwd": _cwd(proc, candidate.pid)}
    argv = _argv(proc, leader)
    if not argv:
        return KEEP
    name = os.path.basename(argv[0])
    if name in SHELLS or name.lstrip("-") in SHELLS or name in skip or process.comm in skip:
        return SKIPPED
    line = shlex.join(argv)
    if len(line) > MAX_COMMAND or redact(line) != line:
        return SKIPPED
    return {"kind": COMMAND, "argv": argv, "cwd": _cwd(proc, leader)}


def _same(a: dict | None, b: dict | None) -> bool:
    """The same record, whenever it was seen."""
    strip = (lambda r: {k: v for k, v in r.items() if k != "at"} if r is not None else None)
    return strip(a) == strip(b)


def next_record(old: dict | None, seen: dict | str | None, identity: str) -> dict | None | str:
    """The tile's record after seeing `seen` in the shell `identity`; KEEP: unchanged."""
    if seen == KEEP:
        return KEEP
    if seen is None:
        if old is not None and old.get("shell") != identity:
            return KEEP  # the shell was started again: the offer stays until it's used or dismissed
        return None
    if seen == SKIPPED:
        return None  # something else runs: an offer goes too
    return {**seen, "shell": identity}


def tick(storage, proc: Path = PROC, pids: dict[int, int] | None = None, now=datetime.now) -> None:
    """The daemon's look at every shell tile (every TICK_SECONDS)."""
    from ccc import managed_sessions

    tiles = storage.shell_tiles()
    if not tiles:
        return
    pids = managed_sessions.shell_pids() if pids is None else pids
    if not pids:
        return  # tmux isn't there (a restart): keep everything
    processes = tile_agents.read_processes(proc)
    skip = skip_list(storage)
    for tile in tiles:
        pid = pids.get(tile.id)
        identity = shell_identity(pid, proc) if pid is not None else None
        if identity is None:
            continue  # its shell doesn't run: keep what we know
        new = next_record(tile.resume, observe(pid, processes, skip, proc), identity)
        if new == KEEP or _same(new, tile.resume):
            continue
        if new is not None:
            new["at"] = now().isoformat(timespec="seconds")
        storage.set_tile_resume(tile.id, new)


# --- the offer ---------------------------------------------------------------------------

def offered(tile, shell_pid: int | None, proc: Path = PROC) -> bool:
    """The tile's record is an offer: its shell runs and isn't the one that saw it."""
    if tile.resume is None or shell_pid is None:
        return False
    identity = shell_identity(shell_pid, proc)
    return identity is not None and tile.resume.get("shell") != identity


def label(record: dict, width: int = 30) -> str:
    """What the offer is called in the tile's title: "claude", "npm run dev"."""
    if record.get("kind") == AGENT:
        text = record.get("agent") or "claude"
    else:
        text = shlex.join(record.get("argv") or [])
    return text if len(text) <= width else text[:width - 1] + "…"


def command(record: dict, folder: str | None = None) -> str | None:
    """The line typed into the shell to run it again (bash, zsh and fish all take it)."""
    cwd = record.get("cwd") or folder
    if record.get("kind") == AGENT:
        session = record.get("session")
        if not session:
            return None
        line = f"claude --resume {shlex.quote(session)}"
        if record.get("config_dir"):
            line = f"CLAUDE_CONFIG_DIR={shlex.quote(record['config_dir'])} {line}"
    elif record.get("kind") == COMMAND and record.get("argv"):
        line = shlex.join(record["argv"])
    else:
        return None
    if cwd:
        line = f"cd {shlex.quote(os.path.expanduser(cwd))} && {line}"
    return line


class ResumeError(Exception):
    """Why the offer can't be taken now (a sentence for the user)."""


def resume(storage, tile_id: int, proc: Path = PROC) -> None:
    """Type the offered command into the tile's shell and run it."""
    from ccc import managed_sessions
    from ccc.i18n import _

    tile = storage.find_board_tile(tile_id)
    if tile is None or not tile.is_shell or tile.resume is None:
        raise ResumeError(_("There is nothing to resume in this tile."))
    pid = managed_sessions.shell_pids().get(tile_id)
    if pid is None:
        raise ResumeError(_("The tile's shell isn't running."))
    if foreground(pid, proc) is not None:
        raise ResumeError(_("Something runs in the tile already."))
    line = command(tile.resume, tile.folder)
    if line is None:
        raise ResumeError(_("There is nothing to resume in this tile."))
    if not managed_sessions.type_in_shell(tile_id, line):
        raise ResumeError(_("Can't type into the tile's shell."))
    # Seen by this shell now: no offer any more (the next tick records what runs).
    storage.set_tile_resume(tile_id, {**tile.resume, "shell": shell_identity(pid, proc)})


def dismiss(storage, tile_id: int) -> None:
    storage.set_tile_resume(tile_id, None)


# --- the screen (opt-in) -------------------------------------------------------------------

def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    temp = path.with_suffix(".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as out:
        out.write(text)
    os.replace(temp, path)


def save_histories(storage, pids: dict[int, int] | None = None) -> None:
    """Every HISTORY_SECONDS: the running shell tiles' last lines into their files; off: the files go."""
    from ccc import managed_sessions

    lines = history_lines(storage)
    if lines <= 0:
        forget_histories()
        return
    tiles = {tile.id for tile in storage.shell_tiles()}
    pids = managed_sessions.shell_pids() if pids is None else pids
    for tile_id in tiles & set(pids):
        text = managed_sessions.capture_shell(tile_id, lines)
        if not text.strip():
            continue
        text = redact(text.rstrip("\n") + "\n")
        path = history_file(tile_id)
        try:
            if path.exists() and path.read_text(errors="replace") == text:
                continue
            _write_private(path, text)
        except OSError:
            continue
    try:
        known = list(state_dir().glob("*.txt"))
    except OSError:
        return
    for path in known:  # a tile that's gone (removed while the daemon was down)
        if path.stem.isdigit() and int(path.stem) not in tiles:
            path.unlink(missing_ok=True)


def forget_histories() -> None:
    try:
        known = list(state_dir().glob("*.txt"))
    except OSError:
        return
    for path in known:
        path.unlink(missing_ok=True)


def forget_history(tile_id: int) -> None:
    try:
        history_file(tile_id).unlink(missing_ok=True)
    except OSError:
        pass
