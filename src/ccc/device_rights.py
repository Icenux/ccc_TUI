"""What a device may reach through the API (#364). A device is the admin — everything, as before — until it is
restricted on the computer (Settings → Connection and updates → Devices → Rights, or `ccc api rights`). A restricted device
(a helper who works on one project, say):

* sees the conversations in its folders (new ones too) and the ones given to it by name, and nothing else of
  ccc's: not the other conversations, their approvals, search hits or projects;
* starts conversations only when it may, only in its folders, only under its accounts, never skipping the
  permission checks;
* reaches none of ccc's own things: settings, workflows, routines, notes, analytics, live sessions, the
  agents, other devices, updating or restarting ccc.

Claude Code itself is not fenced in: a conversation runs as the user, in its folder. What is fenced is what
the device can see and do through ccc (ccc.api_rights does it for each request). The phone cannot change its
own rights; GET /me tells it what they are."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from ccc import api_scope, profiles


@dataclass(frozen=True)
class Rights:
    restricted: bool = False
    # Folders (resolved) whose conversations it sees and where it may start new ones.
    folders: tuple[str, ...] = ()
    # Conversations it sees besides those in its folders.
    conversations: tuple[int, ...] = ()
    # Claude accounts it may use ("" = the one ccc was started with).
    accounts: tuple[str, ...] = ()
    can_create: bool = False

    @property
    def admin(self) -> bool:
        return not self.restricted


ADMIN = Rights()
# What a device starts with when it is restricted: nothing yet but the account ccc was started with.
NEW_RESTRICTED = Rights(restricted=True, accounts=("",))


def _list(raw: str) -> list:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def load(storage, device_id: int | None) -> Rights:
    """The device's rights; a device without any set (or no device: the computer itself) is the admin."""
    if device_id is None:
        return ADMIN
    row = storage.device_rights(device_id)
    if row is None or not row["restricted"]:
        return ADMIN
    return Rights(
        restricted=True,
        folders=tuple(str(f) for f in _list(row["folders"]) if isinstance(f, str)),
        conversations=tuple(int(c) for c in _list(row["conversations"]) if isinstance(c, int)),
        accounts=tuple(a for a in _list(row["accounts"]) if isinstance(a, str)),
        can_create=bool(row["can_create"]),
    )


def save(storage, device_id: int, rights: Rights) -> None:
    """Keep them; the admin's are no rights at all (the row goes)."""
    if rights.admin:
        storage.set_device_rights(device_id, None)
        return
    storage.set_device_rights(device_id, {
        "restricted": True,
        "folders": json.dumps(sorted({str(api_scope.real(f)) for f in rights.folders})),
        "conversations": json.dumps(sorted(set(rights.conversations))),
        "accounts": json.dumps(sorted(set(rights.accounts))),
        "can_create": rights.can_create,
    })


def _inside(path: str | Path, folder: str | Path) -> bool:
    real, base = api_scope.real(path), api_scope.real(folder)
    return real == base or base in real.parents


def sees_path(rights: Rights, path: str | Path) -> bool:
    """Is this folder one of its own (or inside one)?"""
    return rights.admin or any(_inside(path, folder) for folder in rights.folders)


def sees(rights: Rights, queue) -> bool:
    """May it see (and work in) this conversation?"""
    return rights.admin or queue.id in rights.conversations or sees_path(rights, queue.project_path)


def visible_ids(storage, rights: Rights) -> set[int] | None:
    """The conversations it sees (archived too); None = all of them (the admin)."""
    if rights.admin:
        return None
    return {q.id for q in storage.list_queues() if sees(rights, q)}


def account_name(account: str | None) -> str:
    """The account a request means: left out = the default one (★), "" = the one ccc was started with."""
    return profiles.default_name() if account is None else account.strip()


def may_use_account(rights: Rights, account: str | None) -> bool:
    return rights.admin or account_name(account) in rights.accounts


def allowed_folders(storage, rights: Rights) -> list[Path]:
    """Where it may start a conversation: its folders, as far as the API allows them (ccc.api_scope) — a folder
    of its own inside an allowed one, or an allowed one inside a folder of its own."""
    allowed = api_scope.allowed_folders(storage)
    if rights.admin:
        return allowed
    found: set[Path] = set()
    for own in rights.folders:
        mine = api_scope.real(own)
        for base in allowed:
            if mine == base or base in mine.parents:
                found.add(mine)
            elif mine in base.parents:
                found.add(base)
    return sorted(found)


def describe(rights: Rights) -> dict:
    """As GET /me and `ccc api rights` show them."""
    return {
        "admin": rights.admin,
        "folders": list(rights.folders),
        "conversations": list(rights.conversations),
        "accounts": list(rights.accounts),
        "can_create": rights.admin or rights.can_create,
    }


@dataclass
class Draft:
    """Rights being edited (the TUI's Rights window, `ccc api rights`): mutable, saved as Rights."""
    restricted: bool = False
    folders: list[str] = field(default_factory=list)
    conversations: list[int] = field(default_factory=list)
    accounts: list[str] = field(default_factory=list)
    can_create: bool = False

    @classmethod
    def of(cls, rights: Rights) -> Draft:
        if rights.admin:
            start = NEW_RESTRICTED
            return cls(False, list(start.folders), list(start.conversations), list(start.accounts), start.can_create)
        return cls(True, list(rights.folders), list(rights.conversations), list(rights.accounts), rights.can_create)

    def rights(self) -> Rights:
        if not self.restricted:
            return ADMIN
        return Rights(True, tuple(self.folders), tuple(self.conversations), tuple(self.accounts), self.can_create)
