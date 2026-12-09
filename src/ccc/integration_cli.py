"""`ccc integration install|uninstall|status claude`: Claude Code's hooks that tell ccc what an agent in a
board's shell tile does (#410, tile_hooks), and `ccc tile-hook`, the command those hooks run.

Nothing is installed by itself: only this command changes an account's settings.json, and it prints what
it changed. Without `--account` / `--all` it is the account ccc was started with (CLAUDE_CONFIG_DIR, else
~/.claude)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ccc import profiles, statusline, tile_hooks
from ccc.i18n import _
from ccc.folder_browse import short

AGENTS = ("claude",)
SUBCOMMAND = tile_hooks.SUBCOMMAND


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "integration", help=_("Claude Code's hooks that tell ccc what an agent in a shell tile does: install, "
                              "uninstall, status"))
    sub = parser.add_subparsers(dest="action", required=True)
    for action, text in (("install", _("Add ccc's hooks to Claude Code's settings.json (prints what changed)")),
                         ("uninstall", _("Take ccc's hooks out of Claude Code's settings.json")),
                         ("status", _("Show which accounts have ccc's hooks"))):
        one = sub.add_parser(action, help=text)
        one.add_argument("agent", choices=AGENTS)
        which = one.add_mutually_exclusive_group()
        which.add_argument("--account", metavar="NAME", help=_("this ccc account (ccc profile list)"))
        which.add_argument("--all", action="store_true", help=_("every Claude account ccc knows"))
    subparsers.add_parser(SUBCOMMAND, help=argparse.SUPPRESS)


def _accounts(args) -> list[tuple[str, Path]]:
    """(label, config dir) of the accounts the command is about."""
    default = (_("the default account"), profiles.default_config_dir())
    claude = [p for p in profiles.list_profiles() if not p.is_command]
    if args.account:
        profile = profiles.get(args.account.strip().lower())
        if profile is None or profile.is_command:
            raise profiles.ProfileError(_("No account '{name}'.").format(name=args.account))
        return [(profile.name, profile.config_dir)]
    if args.all or args.action == "status":
        seen = {default[1].expanduser().resolve()}
        rest = []
        for profile in claude:
            folder = profile.config_dir.expanduser().resolve()
            if folder not in seen:
                seen.add(folder)
                rest.append((profile.name, profile.config_dir))
        return [default, *rest]
    return [default]


def run(args) -> int:
    try:
        accounts = _accounts(args)
    except profiles.ProfileError as error:
        print(f"ccc: {error}", file=sys.stderr)
        return 1
    failed = False
    for label, folder in accounts:
        settings = short(str(statusline._settings_path(folder)))
        try:
            if args.action == "install":
                events = tile_hooks.install(folder)
                print(_("{account}: added ccc's hooks to {file}: {events}").format(
                    account=label, file=settings, events=", ".join(events)))
            elif args.action == "uninstall":
                events = tile_hooks.uninstall(folder)
                print(_("{account}: took ccc's hooks out of {file}: {events}").format(
                    account=label, file=settings, events=", ".join(events)) if events else
                      _("{account}: no ccc hooks in {file}, nothing changed").format(account=label, file=settings))
            else:
                events = tile_hooks.installed(folder)
                complete = len(events) == len(tile_hooks.HOOKS)
                print(_("{account}: installed ({file})").format(account=label, file=settings) if complete else
                      _("{account}: partly installed ({events}) — run ccc integration install claude again").format(
                          account=label, events=", ".join(events)) if events else
                      _("{account}: not installed").format(account=label))
        except statusline.SetupError as error:
            print(_("{account}: can't change {file}: {error}").format(account=label, file=settings, error=error),
                  file=sys.stderr)
            failed = True
    if args.action == "install" and not failed:
        print(_("Claude Code reads its hooks when it starts: an agent already running in a shell tile uses them "
                "after you start it again. A tile whose shell is older than this ccc gets them once its shell "
                "starts again."))
    return 1 if failed else 0


def hook(raw: str) -> int:
    """`ccc tile-hook`: never fails the hook, never prints (Claude Code would show it)."""
    try:
        tile_hooks.record(raw)
    except Exception:  # noqa: BLE001 — a hook must not break the agent
        pass
    return 0
