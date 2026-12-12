"""The slash commands a conversation can use (Icenux/ccc_android#132), as Claude Code itself lists them — never a list
written into ccc, as Anthropic adds, renames and drops commands between versions.

A message from the app or the TUI's message box goes to Claude Code as `claude -p --resume` (runner), and there only
some commands work: "/context" does, "/btw" answers "isn't available in this environment". So the list is asked from
Claude Code in that same mode and folder: one "initialize" control request on stream-json — the request the Agent SDK
opens a session with — whose answer names every command it would run there (its own, the project's and the person's
commands and skills, the plugins') with a description and what goes after it ("<model>"). Nothing else is sent: no
model is asked, no hook runs, nothing is written (--no-session-persistence).

A conversation whose messages ccc types into an interactive Claude Code (interactive, remote control, a live
terminal) can use more: the commands of the terminal, which Claude Code lists nowhere a program can read. For those
the few of TERMINAL are added — the one list kept in ccc, and the place to update when Claude Code changes them.

The answer is kept for an hour for each account and folder. When Claude Code can't be asked, or answers in a way ccc
doesn't know (a newer Claude Code), the commands of FALLBACK are offered — names only, the safe minimum. Why this way,
and what could break it, is in the maintainers' documentation (ccc_TUI/slash-commands.md)."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

CACHE_PATH = Path.home() / ".local" / "share" / "ccc" / "slash_commands_cache.json"
MAX_AGE_SECONDS = 3600
TIMEOUT_SECONDS = 20
# A command's name as typed after the slash: a plugin's has its name before a colon ("plugin:command").
VALID_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,80}")
_REQUEST_ID = "ccc-commands"


@dataclass(frozen=True)
class SlashCommand:
    name: str  # without the slash
    description: str = ""
    argument_hint: str = ""  # what goes after it: "<model>", "[name]"
    aliases: tuple[str, ...] = field(default_factory=tuple)


# When Claude Code can't be asked: commands every Claude Code has had and that run from a message (-p).
FALLBACK: tuple[SlashCommand, ...] = tuple(
    SlashCommand(name) for name in ("compact", "context", "usage", "init", "review"))

# Commands only an interactive Claude Code has, worth running from a phone (not /exit: that ends the terminal).
TERMINAL: tuple[SlashCommand, ...] = (
    SlashCommand("btw", "Ask a side question without interrupting Claude's work", "<question>"),
    SlashCommand("status", "Show version, model, account and connectivity"),
    SlashCommand("permissions", "Manage allow & deny tool permission rules"),
    SlashCommand("memory", "Edit Claude memory files"),
    SlashCommand("export", "Export the current conversation to a file or clipboard", "[filename]"),
    SlashCommand("rewind", "Restore the code and/or conversation to a previous point"),
    SlashCommand("resume", "Resume a conversation", "[conversation id or search term]"),
    SlashCommand("help", "Show help and available commands"),
)

_lock = threading.Lock()
_refreshing: set[str] = set()


def parse(response) -> list[SlashCommand] | None:
    """The commands of Claude Code's answer to "initialize"; None when it isn't one (another version's shape)."""
    if not isinstance(response, dict) or response.get("type") != "control_response":
        return None
    inner = response.get("response")
    body = inner.get("response") if isinstance(inner, dict) else None
    listed = body.get("commands") if isinstance(body, dict) else None
    if not isinstance(listed, list):
        return None
    found: dict[str, SlashCommand] = {}
    for entry in listed:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        # "__…": Claude Code's own plumbing, never typed by a person.
        if not isinstance(name, str) or name.startswith("_") or not VALID_NAME.fullmatch(name) or name in found:
            continue
        description = entry.get("description") if isinstance(entry.get("description"), str) else ""
        if description.startswith("(removed)"):
            continue  # kept by Claude Code only to say it is gone
        short = entry.get("menuDescription") if isinstance(entry.get("menuDescription"), str) else ""
        hint = entry.get("argumentHint") if isinstance(entry.get("argumentHint"), str) else ""
        aliases = tuple(a for a in entry.get("aliases") or () if isinstance(a, str) and VALID_NAME.fullmatch(a))
        found[name] = SlashCommand(name, (short or description).strip(), hint.strip(), aliases)
    return list(found.values())


def _env(account: str | None) -> dict[str, str] | None:
    from ccc import profiles

    return profiles.claude_env(account)


def fetch(folder: str, account: str | None = None) -> list[SlashCommand] | None:
    """Claude Code's commands in `folder` under `account` now; None when it can't be asked."""
    if not os.path.isdir(folder):
        return None
    request = json.dumps({"type": "control_request", "request_id": _REQUEST_ID, "request": {"subtype": "initialize"}})
    try:
        result = subprocess.run(
            ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
             "--no-session-persistence", "--settings", json.dumps({"disableAllHooks": True})],
            input=request + "\n", capture_output=True, text=True, timeout=TIMEOUT_SECONDS, cwd=folder,
            env=_env(account),
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None
    for line in result.stdout.splitlines():
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        commands = parse(message)
        if commands is not None:
            return commands or None
    return None


def _key(folder: str, account: str | None) -> str:
    return f"{account or ''}\0{os.path.realpath(folder)}"


def _read_cache() -> dict:
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _cached(key: str) -> tuple[list[SlashCommand], float] | None:
    entry = _read_cache().get(key)
    try:
        commands = [SlashCommand(c["name"], c["description"], c["argument_hint"], tuple(c["aliases"]))
                    for c in entry["commands"] if VALID_NAME.fullmatch(c["name"])]
        return (commands, float(entry["fetched_at"])) if commands else None
    except (KeyError, TypeError, ValueError):
        return None


def _write_cache(key: str, commands: list[SlashCommand]) -> None:
    with _lock:
        data = _read_cache()
        data[key] = {"fetched_at": time.time(), "commands": [asdict(c) for c in commands]}
        try:
            CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = CACHE_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(CACHE_PATH)
        except OSError:
            logger.warning("slash commands cache not written", exc_info=True)


def refresh(folder: str, account: str | None = None) -> list[SlashCommand] | None:
    """Ask Claude Code now and keep the answer; None when it couldn't be asked (what was kept stays)."""
    commands = fetch(folder, account)
    if commands:
        _write_cache(_key(folder, account), commands)
    return commands


def _refresh_in_background(folder: str, account: str | None) -> None:
    key = _key(folder, account)
    with _lock:
        if key in _refreshing:
            return
        _refreshing.add(key)

    def run():
        try:
            refresh(folder, account)
        finally:
            with _lock:
                _refreshing.discard(key)

    threading.Thread(target=run, name="ccc-slash-commands", daemon=True).start()


def commands(folder: str, account: str | None = None, terminal: bool = False) -> tuple[list[SlashCommand], bool]:
    """The commands a message in `folder` can use, and whether Claude Code named them (False: FALLBACK); `terminal`:
    the message is typed into an interactive Claude Code, which has the commands of TERMINAL too. The kept answer is
    used (asked again in the background once it is an hour old); without one, Claude Code is asked now."""
    cached = _cached(_key(folder, account))
    if cached is not None:
        listed, fetched_at = cached
        if time.time() - fetched_at > MAX_AGE_SECONDS:
            _refresh_in_background(folder, account)
        from_claude = True
    else:
        fresh = refresh(folder, account)
        listed, from_claude = (fresh, True) if fresh else (list(FALLBACK), False)
    if terminal:
        named = {name for c in listed for name in (c.name, *c.aliases)}
        listed = listed + [c for c in TERMINAL if c.name not in named]
    return listed, from_claude
