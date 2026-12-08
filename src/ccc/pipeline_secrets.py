"""Secrets for workflows (#222): API keys and tokens a workflow uses as
`{{secrets.NAME}}` — in an HTTP header, a shell command, a prompt.

They are kept apart from the database (which other users of the machine
may be able to read, and which goes into backups): one JSON file only you
can read (0600), ~/.local/share/ccc/secrets.json, CCC_SECRETS_FILE to put
it elsewhere. Values never come back out through ccc — `ccc workflow
secrets list` shows names only — and are masked ([redacted]) in what a run
stores and in notifications."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ccc.i18n import _

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def path() -> Path:
    override = os.environ.get("CCC_SECRETS_FILE")
    return Path(override) if override else Path.home() / ".local" / "share" / "ccc" / "secrets.json"


def load() -> dict[str, str]:
    """name → value; {} when the file is missing or broken."""
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}


def names() -> list[str]:
    return sorted(load())


def validate_name(name: str) -> str:
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ValueError(_("A secret's name is letters, digits and _ (not first a digit), at most 64: {name}")
                         .format(name=name))
    return name


def _write(data: dict[str, str]) -> None:
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    # Created 0600 from the start: the value is never readable by others, not even for a moment.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)


def set_secret(name: str, value: str) -> None:
    validate_name(name)
    if not value:
        raise ValueError(_("A secret needs a value."))
    data = load()
    data[name] = value
    _write(data)


def remove(name: str) -> bool:
    data = load()
    if name not in data:
        return False
    del data[name]
    _write(data)
    return True
