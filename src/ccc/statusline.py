"""`ccc statusline`: Claude Code's status line command that tells ccc how
full a conversation's context window is.

Claude Code runs the command from `statusLine` in its settings and gives it
a JSON on stdin — `session_id` and `context_window` (`used_percentage`,
`total_input_tokens`, `context_window_size`). ccc keeps the numbers with
the conversation of that session (`GET /conversations` → `context`).

Set it up in ~/.claude/settings.json:

    "statusLine": {"type": "command", "command": "ccc statusline"}

and to keep your own status line, hand it over — it gets the same input
and its output is what Claude Code shows:

    "statusLine": {"type": "command", "command": "ccc statusline --then '~/.claude/my-line.sh'"}

Must never break the status line: every failure is swallowed.

Settings → Accounts does that setup for an account (connect / disconnect):
a status line of the user's own is kept, handed over with --then.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ccc.storage import Storage

THEN_TIMEOUT_SECONDS = 5
SUBCOMMAND = "statusline"


class SetupError(ValueError):
    """settings.json can't be read or written: it is left as it was."""


def ccc_command() -> str:
    """How Claude Code starts ccc: on PATH, else the ccc beside this Python (an install's venv)."""
    found = shutil.which("ccc")
    if found:
        return found
    beside = Path(sys.executable).with_name("ccc")
    return str(beside) if beside.exists() else "ccc"


def _settings_path(config_dir: Path) -> Path:
    return Path(config_dir) / "settings.json"


def _read_settings(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise SetupError(str(exc.strerror or exc)) from exc
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise SetupError(f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise SetupError(f"{path}: not a JSON object")
    return data


def _write_settings(path: Path, data: dict) -> None:
    """Atomically, keeping the file's permissions; every other key stays as it was."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
        handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=".json")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(data, file, indent=2, ensure_ascii=False)
                file.write("\n")
            os.chmod(temp, mode)
            os.replace(temp, path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise
    except OSError as exc:
        raise SetupError(str(exc.strerror or exc)) from exc


def _current_command(data: dict) -> str:
    line = data.get("statusLine")
    if isinstance(line, dict) and isinstance(line.get("command"), str):
        return line["command"].strip()
    return ""


def _split_ours(command: str) -> tuple[bool, str]:
    """(is it `ccc statusline …`, the --then command it hands over or "")."""
    try:
        words = shlex.split(command)
    except ValueError:
        return False, ""
    if len(words) < 2 or Path(words[0]).name != "ccc" or words[1] != SUBCOMMAND:
        return False, ""
    rest = words[2:]
    if len(rest) == 2 and rest[0] == "--then":
        return True, rest[1]
    return (True, "") if not rest else (False, "")


def state(config_dir: Path) -> tuple[bool, str]:
    """(connected, the user's own status line command — kept under --then when connected, else the one there)."""
    data = _read_settings(_settings_path(config_dir))
    command = _current_command(data)
    ours, then = _split_ours(command)
    return (True, then) if ours else (False, command)


def is_connected(config_dir: Path) -> bool | None:
    """None when settings.json can't be read."""
    try:
        return state(config_dir)[0]
    except SetupError:
        return None


def connect(config_dir: Path, ccc: str | None = None) -> str:
    """Make the account's Claude Code report the context fill to ccc. A status
    line of the user's own goes on under --then. Returns that command ("" if none)."""
    path = _settings_path(config_dir)
    data = _read_settings(path)
    ours, then = _split_ours(_current_command(data))
    if not ours:
        then = _current_command(data)
    command = f"{shlex.quote(ccc or ccc_command())} {SUBCOMMAND}"
    if then:
        command += f" --then {shlex.quote(then)}"
    line = data.get("statusLine") if isinstance(data.get("statusLine"), dict) else {}
    data["statusLine"] = {**line, "type": "command", "command": command}
    _write_settings(path, data)
    return then


def disconnect(config_dir: Path) -> str:
    """Undo connect(): the user's own status line comes back, else there is none. Returns it ("" if none)."""
    path = _settings_path(config_dir)
    data = _read_settings(path)
    ours, then = _split_ours(_current_command(data))
    if not ours:
        return _current_command(data)
    if then:
        data["statusLine"] = {**data["statusLine"], "type": "command", "command": then}
    else:
        del data["statusLine"]
    _write_settings(path, data)
    return then


def parse(raw: str) -> tuple[str, float, int | None, int | None, str | None] | None:
    """(session id, percent, tokens, window, model) of a status line input, None when it carries no context fill."""
    try:
        data = json.loads(raw)
        session_id = data["session_id"]
        context = data["context_window"]
        percent = context["used_percentage"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(session_id, str) or isinstance(percent, bool) or not isinstance(percent, (int, float)):
        return None
    return (session_id, float(percent), _count(context.get("total_input_tokens")), _count(context.get("context_window_size")),
            _model_name(data.get("model")))


def _model_name(model) -> str | None:
    """The model's display name ("Opus 4.7"), else its id; None when the input names none."""
    if isinstance(model, dict):
        for key in ("display_name", "id"):
            value = model.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:80]
    return None


def _count(value) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def run(db_path: str, raw: str, then: str | None = None) -> int:
    parsed = parse(raw)
    if parsed is not None and Path(db_path).exists():
        try:
            Storage(db_path).set_context(*parsed)
        except Exception:  # noqa: BLE001 - the status line must stay quiet
            pass
    if then:
        try:
            done = subprocess.run(then, shell=True, input=raw, capture_output=True, text=True,
                                  timeout=THEN_TIMEOUT_SECONDS)
            sys.stdout.write(done.stdout)
        except (OSError, subprocess.SubprocessError):
            pass
    elif parsed is not None:
        sys.stdout.write(f"ctx {parsed[1]:.0f} %\n")
    return 0
