"""Moving a conversation to another Claude account (#416).

Claude Code keeps a session in the folder of the account it runs under
(ccc.profiles): `projects/<folder>/<id>.jsonl` (the transcript),
`projects/<folder>/<id>/` (tool results, subagents) and `file-history/<id>/`
(the points `/rewind` goes back to). Another account sees none of it, so a
switch copies those files into the new account's folder and the
conversation goes on there with `--resume` and the same id: whole history,
nothing else in ccc changes. The old account keeps its copy (nothing is
deleted); ccc reads the newest one (transcript.find_transcript_path).

The daemon does the switch, in the conversation's own loop
(orchestrator.QueueRuntime) — the one place that starts and ends its
Claude Code, so nothing can start it again under the old account halfway.
The TUI, `ccc conversation account` and the API only check the target and
ask for it (`request`, queues.switch_to).

At a usage limit ccc may switch by itself (`allowed`): Settings says yes
or no for every conversation, a conversation may say otherwise for itself.
It then goes to the signed-in Claude account with the most room left
(`choose_target`); with none, it waits for the reset as before."""
from __future__ import annotations

import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable

from ccc import profiles, transcript
from ccc.i18n import _
from ccc.limits import exhausted_until, highest_use
from ccc.models import Queue, QueueStatus
from ccc.usage_api import ProUsage

SETTING_KEY = "switch_account_at_limit"  # "1": ccc may switch conversations by itself at a limit


class SwitchError(ValueError):
    """The switch can't be done; the message is shown as is."""


def label(name: str) -> str:
    """How an account is named to the user ("" is the one ccc was started with)."""
    return f"'{name}'" if name else _("the default account")


def _claude_account(name: str) -> bool:
    profile = profiles.get(name)
    return profile is None or not profile.is_command


def candidates(current: str) -> list[str]:
    """The Claude accounts a conversation under `current` can move to: the default one and every named Claude
    account, without `current` (agents that are not Claude Code have their own history: never)."""
    names = [""] + [p.name for p in profiles.list_profiles() if not p.is_command]
    return [name for name in names if name != current]


def check(queue: Queue, target: str) -> None:
    """Raises SwitchError when `queue` can't move to account `target` (whether it is working right now is
    `busy`'s question: the daemon waits for that, a request refuses it)."""
    if not _claude_account(queue.profile):
        raise SwitchError(_("'{name}' runs under an agent that is not Claude Code: its history can't move to "
                            "another account.").format(name=queue.name))
    if target and profiles.get(target) is None:
        raise SwitchError(_("No account '{name}'.").format(name=target))
    if not _claude_account(target):
        raise SwitchError(_("'{name}' is an agent that is not Claude Code: a conversation can't move to it.")
                          .format(name=target))
    if target == queue.profile:
        raise SwitchError(_("'{name}' already runs under {account}.").format(name=queue.name, account=label(target)))
    if profiles.has_credentials_file(target) is False:
        raise SwitchError(_("Can't switch to {account}: it is not signed in (Settings → Accounts → Sign in).")
                          .format(account=label(target)))
    if queue.archived:
        raise SwitchError(_("'{name}' is archived — restore it from the Archive first.").format(name=queue.name))


def busy(queue: Queue) -> bool:
    """Is Claude working on something in the conversation right now (a switch would cut it off)?"""
    return queue.status == QueueStatus.RUNNING or queue.live_busy


def request(storage, queue_id: int, target: str) -> None:
    """Ask the daemon to move the conversation to account `target` ("" = the default one). Raises SwitchError
    when it can't, or while Claude works in it."""
    queue = storage.find_queue(queue_id)
    if queue is None:
        raise SwitchError(_("No such conversation."))
    check(queue, target)
    if busy(queue):
        raise SwitchError(_("'{name}' is working right now: wait until it's done, or stop it first.")
                          .format(name=queue.name))
    storage.request_account_switch(queue_id, target)


# --- copying the session -------------------------------------------------------------------------

def _copy_file(source: Path, target: Path) -> None:
    """A copy with a new modification time (never copy2: the copy must be the newest, the live one), written
    under a temporary name first, so a failure never leaves half a file under the real one."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    os.close(fd)
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _copy_tree(source: Path, target: Path) -> None:
    if not source.is_dir():
        return
    for path in source.rglob("*"):
        if path.is_file() and not path.is_symlink():
            _copy_file(path, target / path.relative_to(source))


def copy_session(session_id: str, target_config_dir: Path) -> bool:
    """Copy the session's files from where it lives now (its newest copy) into the account folder
    `target_config_dir`. False when it has no transcript yet (nothing to copy). Raises OSError."""
    source = transcript.find_transcript_path(session_id)
    if source is None:
        return False
    source_config_dir = source.parent.parent.parent  # <config>/projects/<folder>/<id>.jsonl
    folder = target_config_dir / "projects" / source.parent.name
    # The transcript last: until it is there, the target holds nothing that would be taken for the session.
    _copy_tree(source.parent / session_id, folder / session_id)
    _copy_tree(source_config_dir / "file-history" / session_id, target_config_dir / "file-history" / session_id)
    _copy_file(source, folder / source.name)
    return True


def copy_conversation(queue: Queue, target_config_dir: Path) -> bool:
    """Copy what the conversation needs into the account folder: its session, and when it hasn't run yet but
    is to fork another one (`--resume X --fork-session`), session X — the fork reads it under the new account.
    False when there was nothing to copy. Raises OSError."""
    copied = copy_session(queue.session_id, target_config_dir)
    flags = list(queue.first_run_flags or [])
    if not copied and "--resume" in flags[:-1]:
        copied = copy_session(flags[flags.index("--resume") + 1], target_config_dir)
    return copied


# --- switching by itself at a limit --------------------------------------------------------------

def globally_allowed(storage) -> bool:
    return storage.get_setting(SETTING_KEY) == "1"


def set_globally_allowed(storage, value: bool) -> None:
    storage.set_setting(SETTING_KEY, "1" if value else "0")


def allowed(storage, queue: Queue) -> bool:
    """May ccc move this conversation to another account when a usage limit runs out?"""
    return queue.switch_account if queue.switch_account is not None else globally_allowed(storage)


def offered() -> bool:
    """Is there another Claude account to move to at all? Without one nothing about switching is shown."""
    return any(not p.is_command for p in profiles.list_profiles())


def setting_text(storage, queue: Queue) -> str:
    """The conversation's own setting as shown: yes / no / as in Settings (yes|no)."""
    if queue.switch_account is not None:
        return _("yes") if queue.switch_account else _("no")
    return _("as in Settings ({value})").format(value=_("yes") if globally_allowed(storage) else _("no"))


def next_setting(value: bool | None) -> bool | None:
    """What s in the Tasks window makes of it: as in Settings → yes → no → as in Settings."""
    return {None: True, True: False, False: None}[value]


def choose_target(queue: Queue, usage_of: Callable[[str], ProUsage | None], reserve: int | None,
                  now: datetime | None = None) -> str | None:
    """The account to move to at a limit: a signed-in Claude account other than the conversation's whose usage
    is known, with no limit used up and none above the user's reserve — of those the least used. None: none."""
    now = now or datetime.now()
    best: tuple[float, str] | None = None
    for name in candidates(queue.profile):
        if profiles.has_credentials_file(name) is False:
            continue
        usage = usage_of(name)
        if usage is None or exhausted_until(usage, now) is not None:
            continue
        if reserve is not None and exhausted_until(usage, now, threshold=reserve) is not None:
            continue
        use = highest_use(usage) or 0.0
        if best is None or use < best[0]:
            best = (use, name)
    return best[1] if best else None
