"""What ccc.mcp_servers and ccc.plugins share: both read Claude Code's
JSON files and keep a conversation's choice as one marker flag
("--ccc-…=a,b") in its launch flags."""
from __future__ import annotations

import json
from pathlib import Path


def json_object(path: Path) -> dict:
    """The JSON object in a file; {} when it's missing, unreadable or
    something else."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def marker(prefix: str, selected) -> str:
    return prefix + ",".join(sorted(selected))


def selected(prefix: str, flags: list[str] | None) -> list[str] | None:
    """What the marker in `flags` allows; None when there is none."""
    for flag in flags or []:
        if flag.startswith(prefix):
            return [n for n in flag[len(prefix):].split(",") if n]
    return None
