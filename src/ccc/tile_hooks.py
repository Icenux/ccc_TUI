"""Claude Code's hooks as the first source of a shell tile's agent state (#410, opt-in).

tile_agents reads what Claude Code writes about itself (`sessions/<pid>.json`) and, as a fallback, the
bottom of the screen. Hooks say it at the moment it happens: `ccc integration install claude` adds to the
account's settings.json

- `UserPromptSubmit` → working,
- `PermissionRequest` → blocked: a tool waits for your approval (the moment the dialog opens),
- `Notification` with `permission_prompt` (the same, ~6 s later — also a sandboxed command's network
  request, which has no PermissionRequest), `elicitation_dialog` / `elicitation_url_dialog` (an MCP server
  asks you), `agent_needs_input` → blocked; `idle_prompt` → idle,
- `Stop` → idle (the turn ended),

each running `ccc tile-hook`, guarded by `CCC_TILE`: a board's shell tile starts its shell with
`CCC_TILE=<tile id>` (managed_sessions.shell_command), so a Claude Code anywhere else runs nothing but a
`[ -z "$CCC_TILE" ]` test. Nothing installs itself — only that command, which prints what it changed.

`ccc tile-hook` keeps the last event per tile in ccc's runtime folder (STATE_DIR: gone after a reboot).
tile_agents takes it over its other sources while it is fresh: from the same session, not older than
FRESH_SECONDS and newer than the sessions file (once Claude Code writes that again — you approved, it
works on — that is newer and wins)."""
from __future__ import annotations

import json
import os
import shlex
import tempfile
import time
from pathlib import Path

from ccc import statusline

SUBCOMMAND = "tile-hook"
ENV = "CCC_TILE"
# An event older than this says nothing any more (the agent may be gone and back, the hook missed one).
FRESH_SECONDS = 30 * 60.0

WORKING, BLOCKED, IDLE = "working", "blocked", "idle"

# (hook event, matcher or None): what `install` adds. A PermissionRequest hook that prints nothing decides
# nothing — the dialog is shown as without it.
HOOKS: tuple[tuple[str, str | None], ...] = (
    ("UserPromptSubmit", None),
    ("PermissionRequest", None),
    ("Notification", "permission_prompt|elicitation_dialog|elicitation_url_dialog|agent_needs_input|idle_prompt"),
    ("Stop", None),
)
_NOTIFICATIONS = {"permission_prompt": BLOCKED, "elicitation_dialog": BLOCKED, "elicitation_url_dialog": BLOCKED,
                  "agent_needs_input": BLOCKED, "idle_prompt": IDLE}


def state_dir() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(runtime) / "ccc" if runtime else Path(tempfile.gettempdir()) / f"ccc-{os.getuid()}"
    return base / "tiles"


def state_file(tile_id: int) -> Path:
    return state_dir() / f"{tile_id}.json"


# --- the hook --------------------------------------------------------------------

def state_of(event: dict) -> str | None:
    """What a hook's input (Claude Code's JSON on stdin) says the agent does; None: nothing to keep."""
    name = event.get("hook_event_name")
    if name == "UserPromptSubmit":
        return WORKING
    if name == "PermissionRequest":
        return BLOCKED
    if name == "Stop":
        return IDLE
    if name == "Notification":
        return _NOTIFICATIONS.get(event.get("notification_type") or "")
    return None


def record(raw: str, env: dict[str, str] | None = None, now: float | None = None) -> bool:
    """`ccc tile-hook`: keep what the event says for the tile in CCC_TILE. Never fails the hook: False
    when there is nothing to keep (no tile, no JSON, an event ccc doesn't use) or it can't be written."""
    env = os.environ if env is None else env
    tile = (env.get(ENV) or "").strip()
    if not tile.isdigit():
        return False
    try:
        event = json.loads(raw or "{}")
    except ValueError:
        return False
    if not isinstance(event, dict):
        return False
    state = state_of(event)
    if state is None:
        return False
    data = {"state": state, "event": event.get("notification_type") or event.get("hook_event_name"),
            "session_id": event.get("session_id"), "at": time.time() if now is None else now}
    path = state_file(int(tile))
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".tile-")
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(data, file)
        os.replace(temp, path)
    except OSError:
        return False
    return True


def read(tile_id: int) -> dict | None:
    try:
        data = json.loads(state_file(tile_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("state") in (WORKING, BLOCKED, IDLE) else None


def fresh(hook: dict | None, session_id: str | None, reported_at: float | None, now: float | None = None) -> bool:
    """The hook's event still says what the agent does: the same session, at most FRESH_SECONDS old and
    not older than what the agent last wrote about itself (`reported_at`, the sessions file's mtime)."""
    if hook is None or not isinstance(hook.get("at"), (int, float)):
        return False
    now = time.time() if now is None else now
    if now - hook["at"] > FRESH_SECONDS:
        return False
    if session_id and hook.get("session_id") and hook["session_id"] != session_id:
        return False
    return reported_at is None or hook["at"] >= reported_at


def clear(tile_id: int) -> None:
    """The tile is gone (or its shell was started again)."""
    state_file(tile_id).unlink(missing_ok=True)


# --- install ---------------------------------------------------------------------

def hook_command(ccc: str | None = None) -> str:
    return f'[ -z "${ENV}" ] || {shlex.quote(ccc or statusline.ccc_command())} {SUBCOMMAND}'


def _ours(entry) -> bool:
    """A hook entry (one of settings.hooks.<event>[*].hooks) is ccc's."""
    if not isinstance(entry, dict) or not isinstance(entry.get("command"), str):
        return False
    words = entry["command"].split()
    return ENV in entry["command"] and bool(words) and words[-1] == SUBCOMMAND


def _groups(data: dict, event: str) -> list:
    hooks = data.get("hooks")
    groups = hooks.get(event) if isinstance(hooks, dict) else None
    return groups if isinstance(groups, list) else []


def installed(config_dir: Path) -> list[str]:
    """The events ccc's hook is in (settings.json of that account). SetupError when it can't be read."""
    data = statusline._read_settings(statusline._settings_path(config_dir))
    return [event for event, _matcher in HOOKS
            if any(_ours(h) for g in _groups(data, event) if isinstance(g, dict)
                   for h in (g.get("hooks") if isinstance(g.get("hooks"), list) else []))]


def _strip(data: dict) -> list[str]:
    """Take ccc's hooks out of `data`; the events they were in. Groups and events left empty go too."""
    removed = []
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return removed
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept = []
        for group in groups:
            entries = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(entries, list) or not any(_ours(h) for h in entries):
                kept.append(group)
                continue
            removed.append(event)
            rest = [h for h in entries if not _ours(h)]
            if rest:
                kept.append({**group, "hooks": rest})
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if not hooks:
        del data["hooks"]
    return removed


def install(config_dir: Path, ccc: str | None = None) -> list[str]:
    """Add ccc's hooks (again: an older command is replaced); the events added. Every other hook and
    setting stays. SetupError when settings.json can't be read or written."""
    path = statusline._settings_path(config_dir)
    data = statusline._read_settings(path)
    _strip(data)
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    command = hook_command(ccc)
    for event, matcher in HOOKS:
        group = {"hooks": [{"type": "command", "command": command}]}
        if matcher:
            group = {"matcher": matcher, **group}
        hooks[event] = [*(hooks.get(event) if isinstance(hooks.get(event), list) else []), group]
    data["hooks"] = hooks
    statusline._write_settings(path, data)
    return [event for event, _matcher in HOOKS]


def uninstall(config_dir: Path) -> list[str]:
    """Take ccc's hooks out; the events they were in ([] when there were none: the file isn't touched)."""
    path = statusline._settings_path(config_dir)
    data = statusline._read_settings(path)
    removed = _strip(data)
    if removed:
        statusline._write_settings(path, data)
    return removed
