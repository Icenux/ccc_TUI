"""Which MCP servers a conversation may use. Claude Code loads every server
it finds (user, project, local, claude.ai connectors) and puts all their
tool definitions into the context of every turn; with `--strict-mcp-config`
it loads only the servers handed over with `--mcp-config`.

A conversation stores just the *names* it allows, as one marker flag
(MARKER) in its launch flags. The server definitions — which can hold
tokens in `env` / `headers` — are looked up when `claude` is started
(resolve_flags) and never stored in the database, shown or logged by ccc.
They reach `claude` through a private file (0600), not the command line,
where every local user could read them.

Servers of a project's `.mcp.json` are offered only once the user has
approved them for that project in Claude Code itself (it asks before
running them): a repository must not get a command run just because a
remembered choice names a server it defines."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import time
from pathlib import Path

from ccc import claude_config, profiles
from ccc.claude_config import json_object

logger = logging.getLogger(__name__)

# Launch-flag marker: "--ccc-mcp=a,b" allows servers a and b, "--ccc-mcp="
# none (ccc's own server is attached by the orchestrator where approvals need it).
MARKER = "--ccc-mcp="
OWN_SERVER = "ccc"


def claude_json_path(profile: str = "") -> Path:
    if profile and profiles.get(profile):
        return profiles.config_dir(profile) / ".claude.json"
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home()) / ".claude.json"


def _read_servers(path: Path, project_path: str | None = None) -> dict[str, dict]:
    """The `mcpServers` of a JSON file — top level, or of one project's
    entry (`projects[project_path]`) in ~/.claude.json."""
    data = json_object(path)
    if project_path is not None:
        data = (data.get("projects") or {}).get(project_path)
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return {}
    return {name: cfg for name, cfg in servers.items() if isinstance(cfg, dict) and valid_name(name)}


def valid_name(name: str) -> bool:
    return bool(name) and name != OWN_SERVER and "," not in name and "=" not in name


def approved_project_servers(project: str, names, profile: str = "") -> set[str]:
    """Which of the `.mcp.json` servers `names` the user approved for
    `project`, as Claude Code records it: in the project's entry of
    ~/.claude.json or in the user's own settings.json (never in the
    project's, which the repository controls)."""
    entry = (json_object(claude_json_path(profile)).get("projects") or {}).get(project)
    entry = entry if isinstance(entry, dict) else {}
    settings_dir = profiles.config_dir(profile)
    user_settings = json_object(settings_dir / "settings.json")
    approved: set[str] = set()
    disabled: set[str] = set()
    for source in (entry, user_settings):
        if source.get("enableAllProjectMcpServers") is True:
            approved |= set(names)
        for key, into in (("enabledMcpjsonServers", approved), ("disabledMcpjsonServers", disabled)):
            listed = source.get(key)
            if isinstance(listed, list):
                into |= {n for n in listed if isinstance(n, str)}
    return approved - disabled  # a rejection anywhere wins


def switched_off(project_path: str, profile: str = "") -> set[str]:
    """Servers the user switched off for `project_path` in Claude Code's /mcp (`disabledMcpServers` of the
    project's entry in ~/.claude.json): ccc doesn't start them for the project's conversations either (#430)."""
    if not project_path.strip():
        return set()
    project = str(Path(project_path).expanduser())
    entry = (json_object(claude_json_path(profile)).get("projects") or {}).get(project)
    listed = entry.get("disabledMcpServers") if isinstance(entry, dict) else None
    return {n for n in listed if isinstance(n, str)} if isinstance(listed, list) else set()


def discover(project_path: str, profile: str = "") -> dict[str, dict]:
    """Servers Claude Code would load in `project_path`, by name: user
    config, then the project's approved .mcp.json servers, then local (per
    project) config — the later one wins, as in Claude Code."""
    servers = _read_servers(claude_json_path(profile))
    if not project_path.strip():
        return servers  # no folder yet: only the user's own servers
    project = str(Path(project_path).expanduser())
    from_project = _read_servers(Path(project) / ".mcp.json")
    approved = approved_project_servers(project, from_project, profile)
    servers |= {name: cfg for name, cfg in from_project.items() if name in approved}
    servers |= _read_servers(claude_json_path(profile), project)
    return servers


def names(project_path: str, profile: str = "") -> list[str]:
    return sorted(discover(project_path, profile))


def config_dir() -> Path:
    """Where the private config files for `claude` go (0700)."""
    return Path(os.environ.get("CCC_MCP_DIR") or Path.home() / ".local" / "share" / "ccc" / "mcp")


def write_config(config: dict) -> str:
    """The config as a private file (0600) and its path. Named by its
    content, so a running interactive session keeps its file and the same
    choice reuses it."""
    text = json.dumps(config, sort_keys=True)
    directory = config_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    path = directory / f"{hashlib.sha256(text.encode()).hexdigest()[:20]}.json"
    if not path.exists():
        # Written aside and renamed: a `claude` starting meanwhile never reads half a file.
        fd, temporary = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")  # 0600
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(temporary, path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        # A new file means a choice or a definition changed (a rotated token,
        # a removed server): the ones it replaced mustn't stay on disk for good.
        prune_configs(path)
    return str(path)


# A file this young may belong to a `claude` that is only just starting.
PRUNE_MIN_AGE_SECONDS = 3600


def _command_lines() -> bytes | None:
    """The command lines of the running processes, joined; None where they
    can't be read (no /proc): nothing is known, nothing is removed."""
    try:
        pids = [name for name in os.listdir("/proc") if name.isdigit()]
    except OSError:
        return None
    found = []
    for pid in pids:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as handle:
                found.append(handle.read())
        except OSError:
            continue  # it ended meanwhile, or it's someone else's
    return b"\x00".join(found) if found else None


def prune_configs(keep: Path, now: float | None = None) -> int:
    """Remove the files of write_config() that nothing uses any more —
    they can hold tokens. A file stays while a running process was started
    with its path (an interactive `claude` in tmux lives for days), while
    it's young, and `keep` always. Returns how many went."""
    running = _command_lines()
    if running is None:
        return 0
    now = time.time() if now is None else now
    removed = 0
    try:
        files = list(keep.parent.glob("*.json"))
    except OSError:
        return 0
    for path in files:
        try:
            if (path == keep or os.fsencode(path) in running
                    or now - path.stat().st_mtime < PRUNE_MIN_AGE_SECONDS):
                continue
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def marker(selected) -> str:
    return claude_config.marker(MARKER, selected)


def selected_names(flags: list[str] | None) -> list[str] | None:
    """Names allowed by the marker in `flags`; None when there is none
    (all servers, as before)."""
    return claude_config.selected(MARKER, flags)


def resolve_flags(flags: list[str] | None, project_path: str, profile: str = "") -> list[str] | None:
    """`flags` with the marker replaced by what `claude` understands:
    --strict-mcp-config plus --mcp-config for the allowed servers that still
    exist and the user hasn't switched off in Claude Code's /mcp (#430).
    Without a marker `flags` come back unchanged."""
    if flags is None or not any(f.startswith(MARKER) for f in flags):
        return flags
    off = switched_off(project_path, profile)
    wanted = [name for name in selected_names(flags) or [] if name not in off]
    found = discover(project_path, profile)
    for name in wanted:
        if name not in found:
            logger.warning("MCP server '%s' is no longer configured; skipped", name)
    config = {"mcpServers": {name: found[name] for name in wanted if name in found}}
    resolved: list[str] = []
    for flag in flags:
        if flag.startswith(MARKER):
            resolved.append("--strict-mcp-config")
            if config["mcpServers"]:
                resolved += ["--mcp-config", write_config(config)]
        else:
            resolved.append(flag)
    return resolved
