"""`ccc profile list | add NAME [--folder DIR] | add-api NAME --run CMD … | login NAME | remove NAME
| default [NAME | --clear]`:
the Claude accounts and other agents conversations can run under
(ccc.profiles, #239, #226)."""
from __future__ import annotations

import argparse
import getpass
import subprocess
import sys

from ccc import profiles
from ccc.i18n import _


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser("profile", help=_("Claude accounts: list, add, sign in, remove"))
    sub = parser.add_subparsers(dest="profile_command", required=True)
    sub.add_parser("list", help=_("List the accounts"))
    add = sub.add_parser("add", help=_("Add an account (its own folder; then sign in with `ccc profile login NAME`)"))
    add.add_argument("name")
    add.add_argument("--folder", help=_("the account's folder (default: ~/.claude-NAME)"))
    api = sub.add_parser("add-api", help=_("Add another agent / API (no Claude Code or Anthropic account needed)"))
    api.add_argument("name")
    api.add_argument("--run", required=True, help=_("command line of one run; placeholders {prompt} {model} {url} {session_id} {project}"))
    api.add_argument("--interactive", default="", help=_("command line of the interactive session (default: --run)"))
    api.add_argument("--resume", default="", help=_("command line when a conversation continues (default: --run)"))
    api.add_argument("--url", default="", help=_("API address ({url})"))
    api.add_argument("--model", default="", help=_("model name ({model})"))
    api.add_argument("--env", action="append", default=[], metavar="NAME=VALUE",
                     help=_("environment variable of the agent; VALUE may use {url} {key} {model} (repeatable)"))
    api.add_argument("--key-stdin", action="store_true", help=_("read the API key from stdin instead of asking for it"))
    login = sub.add_parser("login", help=_("Sign in to an account (runs `claude auth login` for it)"))
    login.add_argument("name")
    remove = sub.add_parser("remove", help=_("Forget an account (its folder and login stay on disk)"))
    remove.add_argument("name")
    default = sub.add_parser("default", help=_("Show or set the account new conversations use when none is chosen"))
    default.add_argument("name", nargs="?", help=_("the account (without it: show the current one)"))
    default.add_argument("--clear", action="store_true",
                         help=_("no default account: new conversations use the one ccc was started with"))
    switch = sub.add_parser("auto-switch", help=_(
        "Show or set whether ccc moves a conversation to another account by itself at a usage limit"))
    switch.add_argument("value", nargs="?", choices=("on", "off"), help=_("without it: show the current setting"))


def _state(name: str) -> str:
    if (profile := profiles.get(name)) is not None and profile.is_command:
        return "API"
    saved = profiles.has_credentials_file(name)
    if saved is None:
        return "?"
    return _("signed in") if saved else _("not signed in")


def _default(args: argparse.Namespace) -> int:
    if args.clear and args.name:
        print(_("Give either an account or --clear, not both."))
        return 1
    if args.clear:
        profiles.set_default("")
        print(_("No default account: new conversations use the one ccc was started with ({folder}).").format(
            folder=profiles.default_config_dir()))
        return 0
    if args.name:
        try:
            profiles.set_default(args.name)
        except profiles.ProfileError as error:
            print(error)
            return 1
        print(_("New conversations use account '{name}' unless another is chosen; the existing ones keep theirs.").format(
            name=args.name.strip()))
        return 0
    name = profiles.default_name()
    if name:
        print(_("Default account of new conversations: {name}").format(name=name))
    else:
        print(_("No default account: new conversations use the one ccc was started with ({folder}).").format(
            folder=profiles.default_config_dir()))
    return 0


def _auto_switch(args, storage, caller=None) -> int:
    """`ccc profile auto-switch [on|off]` (#416): Settings → Accounts' "at a usage limit, move…". Only a person
    sets it (as `ccc conversation account`): an agent would decide which account every conversation spends."""
    from ccc import account_switch, agent_calls

    if storage is None:
        from ccc.cli import default_db_path
        from ccc.storage import Storage

        storage = Storage(str(default_db_path()))
    if args.value is not None:
        if (caller if caller is not None else agent_calls.find(storage)).agent:
            print(_("Only you move a conversation to another account, not an agent."))
            return agent_calls.FORBIDDEN
        account_switch.set_globally_allowed(storage, args.value == "on")
    if account_switch.globally_allowed(storage):
        print(_("At a usage limit ccc moves a conversation to another signed-in account with room left (unless the "
                "conversation says otherwise: ccc conversation auto-switch)."))
    else:
        print(_("At a usage limit a conversation waits for the reset (unless it says otherwise: "
                "ccc conversation auto-switch)."))
    return 0


def run(args: argparse.Namespace, storage=None, caller=None) -> int:
    command = args.profile_command
    if command == "auto-switch":
        return _auto_switch(args, storage, caller)
    if command == "list":
        default = profiles.default_name()
        print(f"{'(default)':<16} {profiles.default_config_dir()}")
        for profile in profiles.list_profiles():
            mark = "  " + _("* new conversations") if profile.name == default else ""
            print(f"{profile.name:<16} {profile.config_dir}  [{_state(profile.name)}]{mark}")
        return 0
    if command == "default":
        return _default(args)
    if command == "add":
        try:
            profile = profiles.add(args.name, args.folder)
        except profiles.ProfileError as error:
            print(error)
            return 1
        print(_("Account '{name}' added ({folder}). Sign in: ccc profile login {name}").format(name=profile.name, folder=profile.config_dir))
        return 0
    if command == "add-api":
        env = {}
        for item in args.env:
            variable, separator, value = item.partition("=")
            if not separator or not profiles.ENV_NAME_RE.match(variable):
                print(_("--env must be NAME=VALUE: {item}").format(item=item))
                return 1
            env[variable] = value
        uses_key = any("{key}" in value for value in env.values())
        key = ""
        if uses_key:
            key = sys.stdin.readline().strip() if args.key_stdin or not sys.stdin.isatty() else getpass.getpass(_("API key: "))
        try:
            profile = profiles.add_command(
                args.name, run=args.run, interactive=args.interactive, resume=args.resume,
                url=args.url, model=args.model, key=key, env=env,
            )
        except profiles.ProfileError as error:
            print(error)
            return 1
        print(_("Agent '{name}' added. Choose it when starting a conversation.").format(name=profile.name))
        print(_(profiles.API_LIMITS_NOTICE))
        return 0
    if command == "remove":
        if not profiles.remove(args.name):
            print(_("No account '{name}'.").format(name=args.name))
            return 1
        print(_("Account '{name}' forgotten; its folder was left alone.").format(name=args.name))
        return 0
    if command == "login":
        if profiles.get(args.name) is None:
            print(_("No account '{name}'.").format(name=args.name))
            return 1
        try:
            return subprocess.run(["claude", "auth", "login"], env=profiles.env_for(args.name)).returncode
        except FileNotFoundError:
            print(_("The claude command was not found."))
            return 1
    return 1
