"""What the user changed inside a conversation's Claude Code with its own slash commands (#430): `/model` and
`/remote-control`. Claude Code writes each one into the session's transcript — the command, then what it answered
(`Set model to …`, `Remote Control disconnected.`). When ccc starts the conversation's `claude` again
(managed_sessions.build_interactive_command: after a restart, a limit, a crash), these choices win over the
conversation's launch flags and ccc's defaults: they are the user's own (#430).

MCP servers switched off in `/mcp` are Claude Code's own setting of the project, not the transcript's:
mcp_servers.resolve_flags leaves them out."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

_COMMAND_RE = re.compile(r"<command-name>/([\w-]+)</command-name>")
_STDOUT_RE = re.compile(r"<local-command-stdout>(.*?)</local-command-stdout>", re.DOTALL)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_MODEL_RE = re.compile(r"Set model to\s+`?([^`\n]+?)`?(?:\s+and saved\b.*)?\s*$", re.DOTALL)
# The families Claude Code's --model takes as an alias; "Opus 5.5 (1M context)" → "opus[1m]".
_FAMILIES = ("opus", "sonnet", "haiku", "fable")


@dataclass(frozen=True)
class Choices:
    # The model `/model` chose last: an alias or a model id for --model; "" = Claude Code's default (no --model);
    # None = never changed in this conversation.
    model: str | None = None
    # `/remote-control` last turned it on (True) or off (False); None = never used in this conversation.
    remote_control: bool | None = None


def model_flag(answer: str) -> str | None:
    """What --model gets for Claude Code's answer to `/model` ("Set model to `Opus 5.5` and saved…", "Set model to
    opus"); "" for its default; None when the answer is something else."""
    match = _MODEL_RE.search(_ANSI_RE.sub("", answer).strip())
    if match is None:
        return None
    name = match.group(1).strip()
    lowered = name.lower()
    if lowered.startswith("default"):
        return ""
    family = next((f for f in _FAMILIES if lowered == f or lowered.startswith((f + " ", f + "["))), None)
    if family is None:
        return name if re.fullmatch(r"[\w.\-\[\]]+", name) else None  # a model id as it was typed
    return family + ("[1m]" if "1m" in lowered else "")


def _texts(entry: dict) -> list[str]:
    """The text an entry carries: a system entry's `content`, a user message's string or text blocks."""
    if entry.get("type") == "system":
        content = entry.get("content")
        return [content] if isinstance(content, str) else []
    if entry.get("type") != "user":
        return []
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    return []


def read(path: Path | None) -> Choices:
    """The user's last `/model` and `/remote-control` in the transcript at `path`."""
    if path is None:
        return Choices()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return Choices()
    if "<command-name>/model<" not in text and "<command-name>/remote-control<" not in text:
        return Choices()
    model: str | None = None
    remote: bool | None = None
    pending: str | None = None  # the command whose answer comes next
    for line in text.splitlines():
        if "command-name>" not in line and "local-command-stdout>" not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        for chunk in _texts(entry):
            for found in re.finditer(rf"{_COMMAND_RE.pattern}|{_STDOUT_RE.pattern}", chunk, re.DOTALL):
                command, answer = found.group(1), found.group(2)
                if command is not None:
                    pending = command
                    if command == "remote-control":
                        remote = True  # turning it on answers in its own dialog, not in the transcript
                    continue
                if pending == "model":
                    chosen = model_flag(answer)
                    if chosen is not None:
                        model = chosen
                elif pending == "remote-control" and "disconnected" in answer.lower():
                    remote = False
                pending = None
    return Choices(model, remote)


def apply(flags: list[str], choices: Choices) -> list[str]:
    """Launch flags with the user's `/model` in place of the conversation's --model."""
    flags = list(flags)
    if choices.model is None:
        return flags
    while "--model" in flags[:-1]:
        at = flags.index("--model")
        del flags[at:at + 2]
    return flags + (["--model", choices.model] if choices.model else [])
