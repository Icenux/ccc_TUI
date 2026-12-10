"""`ccc api …` — the HTTP API for the Android app (ccc.api): run it, make
the token the app needs, list the devices signed in and sign one out."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from ccc import api, api_audit, api_scope, pairing
from ccc.i18n import _
from ccc.models import REVOKED_BY_COMPUTER


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser("api", help=_("HTTP API for the Android app (serve, token, pair, devices)"))
    sub = parser.add_subparsers(dest="api_command", required=True)
    serve = sub.add_parser("serve", help=_("Run the API (what the ccc-api service runs)"))
    serve.add_argument("--host", default=api.DEFAULT_HOST,
                       help=_("address to listen on (default {host}: reach it through tailscale serve)").format(
                           host=api.DEFAULT_HOST))
    serve.add_argument("--port", type=int, default=api.DEFAULT_PORT)
    token = sub.add_parser("token", help=_("Make the token the app signs in with (shown once)"))
    token.add_argument("--new", action="store_true", help=_("make a new one; every device is signed out"))
    pair = sub.add_parser("pair", help=_("Show a QR code the app scans to sign in (good for 5 minutes)"))
    pair.add_argument("--server", help=_("the API's address, if ccc can't find it (https://…ts.net)"))
    pair.add_argument("--image", nargs="?", const="", metavar="FILE",
                      help=_("save the QR as a picture (default ~/Pictures/ccc-pair-qr.png) instead of drawing it in the terminal"))
    roots = sub.add_parser("roots", help=_("Folders the app may start conversations in (none set: only those ccc already knows)"))
    roots.add_argument("--add", metavar="FOLDER", help=_("allow this folder and everything inside it"))
    roots.add_argument("--remove", metavar="FOLDER", help=_("stop allowing this folder"))
    skip = sub.add_parser("skip-permissions", help=_("Whether the app may start conversations that skip every permission check, and workflows"))
    skip.add_argument("state", choices=("on", "off"), nargs="?", help=_("leave out to show the state"))
    log = sub.add_parser("log", help=_("What the devices did: changes, refusals and pairings (newest last)"))
    log.add_argument("-n", type=int, default=50, help=_("how many entries (default 50)"))
    sub.add_parser("doctor", help=_("Check the API's security: where it listens, file permissions, devices, limits, alarms"))
    devices = sub.add_parser("devices", help=_("List the devices signed in"))
    devices.add_argument("--all", action="store_true", help=_("also the devices signed out (history, read only)"))
    revoke = sub.add_parser("revoke", help=_("Sign a device out"))
    revoke.add_argument("id", type=int, help=_("its number from `ccc api devices`"))
    rights = sub.add_parser("rights", help=_("What a device may: everything (admin) or only its folders, "
                                              "conversations and accounts (restricted)"))
    rights.add_argument("id", type=int, help=_("its number from `ccc api devices`"))
    role = rights.add_mutually_exclusive_group()
    role.add_argument("--admin", action="store_true", help=_("everything, as a device without rights set"))
    role.add_argument("--restricted", action="store_true",
                      help=_("only what is given below (any of the options below restricts it too)"))
    for name, metavar, what in (("folder", "FOLDER", _("a folder whose conversations it sees and where it may start new ones")),
                                ("conversation", "ID", _("a conversation it sees besides those in its folders")),
                                ("account", "NAME", _('a Claude account it may use ("" = the one ccc was started with)'))):
        kind = int if name == "conversation" else str
        rights.add_argument(f"--add-{name}", action="append", default=[], metavar=metavar, type=kind, help=what)
        rights.add_argument(f"--remove-{name}", action="append", default=[], metavar=metavar, type=kind)
    rights.add_argument("--create", choices=("on", "off"), help=_("whether it may start conversations"))


def run(storage, db_path: str, args: argparse.Namespace) -> int:
    if args.api_command == "serve":
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        if api.serve(db_path, args.host, args.port):
            from ccc.updates import UPGRADED_EXIT

            return UPGRADED_EXIT  # systemd starts it again, on the new code
        return 0
    if args.api_command == "pair":
        return _pair(storage, args.server, getattr(args, "image", None))
    if args.api_command == "roots":
        return _roots(storage, args.add, args.remove)
    if args.api_command == "skip-permissions":
        if args.state:
            api_scope.set_skip_allowed(storage, args.state == "on")
        print(_("The app may start conversations that skip permission checks: {state}.").format(
            state=_("yes") if api_scope.skip_allowed(storage) else _("no")))
        return 0
    if args.api_command == "log":
        entries = storage.list_audit(max(1, args.n))  # a negative number would list everything
        for entry in reversed(entries):
            e = {k: api_audit.clean(str(v), 400) for k, v in entry.items()}  # rows written before the cleaning, too
            # Asked of the row itself: cleaned, a missing device is the text "None".
            who = f"{e['device_name']} ({e['device_id']})" if entry["device_id"] is not None else "—"
            print(f"{e['at'][:19].replace('T', ' ')}  {e['status']}  {e['method']:<6} {e['path']}  {e['detail']}  ·  {who}  {e['ip']}".rstrip())
        if not entries:
            print(_("Nothing logged yet."))
        return 0
    if args.api_command == "doctor":
        from ccc import api_doctor

        checks = api_doctor.run_checks(storage, db_path)
        marks = {api_doctor.OK: "✓", api_doctor.WARN: "!", api_doctor.FAIL: "✗"}
        for check in checks:
            print(f"{marks[check.level]} {check.text}")
        return 1 if any(c.level == api_doctor.FAIL for c in checks) else 0
    if args.api_command == "devices":
        devices = storage.list_devices(include_revoked=args.all)
        for device in devices:
            seen = device.last_seen_at.strftime("%Y-%m-%d %H:%M") if device.last_seen_at else _("never")
            # The name and the address came from the phone (rows written before they were cleaned, too).
            name, address = api_audit.clean(device.name, api.DEVICE_NAME_LENGTH), api_audit.clean(device.last_ip or "", 64)
            line = f"{device.id:>3}  {name}  ·  {_('last seen')} {seen}  {address}".rstrip()
            if device.revoked_at:
                line += f"  ·  {_('signed out')} {device.revoked_at.strftime('%Y-%m-%d %H:%M')} ({api.revoked_label(device)})"
            print(line)
        if not devices:
            print(_("No device is signed in."))
        return 0
    if args.api_command == "revoke":
        if not storage.revoke_device(args.id, REVOKED_BY_COMPUTER):
            print(_("No such device."))
            return 1
        print(_("Signed out."))
        return 0
    if args.api_command == "rights":
        return _rights(storage, args)
    if api.has_token(storage) and not args.new:
        print(_("A token is set. ccc keeps only its fingerprint, so it can't show it again — "
                "`ccc api token --new` makes a new one (every device is signed out)."))
        return 0
    print(api.new_token(storage))
    print(_("Enter it in the app now — it isn't shown again. Every token made before no longer works."))
    return 0


def _pair(storage, server: str | None, image: str | None = None) -> int:
    server = (server or "").strip().rstrip("/") or pairing.server_url(storage)
    if not server:
        print(_("ccc can't tell where the app reaches the API. Put it on the tailnet (tailscale serve --bg 8737) "
                "or give the address: ccc api pair --server https://<computer>.<tailnet>.ts.net"))
        return 1
    if not pairing.api_reachable(server):
        print(_("Warning: the API doesn't answer at {server} — the phone couldn't pair. Start it: systemctl --user start ccc-api").format(server=server),
              file=sys.stderr)
    code, expires = pairing.new_code(storage)
    if image is not None:
        path = Path(image).expanduser() if image else Path.home() / "Pictures" / "ccc-pair-qr.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        pairing.save_png(pairing.payload(server, code), path)
        print(_("QR saved as a picture: {path}").format(path=path))
    else:
        # Black on white whatever the terminal's colours: a scanner needs dark modules on a light ground.
        for line in pairing.qr_lines(pairing.payload(server, code)):
            print(f"\033[30;47m{line}\033[0m")
    print(_("Scan it in the app (Connect → Scan QR). Good until {time}, once.").format(time=expires.strftime("%H:%M")))
    print(_("Address: {server}").format(server=server))
    return 0


def _roots(storage, add: str | None, remove: str | None) -> int:
    try:
        if add:
            print(_("Allowed: {path}").format(path=api_scope.add_root(storage, add)))
        if remove and not api_scope.remove_root(storage, remove):
            print(_("That folder wasn't allowed."))
            return 1
    except ValueError as exc:
        print(exc)
        return 1
    chosen = api_scope.roots(storage)
    print(_("The app may start conversations in:") if chosen
          else _("No folder set: the app may use only the folders ccc already knows:"))
    for folder in chosen or api_scope.allowed_folders(storage):
        print(f"  {folder}")
    return 0


def _rights(storage, args: argparse.Namespace) -> int:
    """`ccc api rights ID [--admin | --restricted] [--add-/--remove-folder|conversation|account …] [--create on|off]`."""
    from ccc import device_rights

    device = storage.device_by_id(args.id)
    if device is None or device.revoked_at is not None:
        print(_("No such device."))
        return 1
    draft = device_rights.Draft.of(device_rights.load(storage, device.id))
    changes = (args.add_folder, args.remove_folder, args.add_conversation, args.remove_conversation,
               args.add_account, args.remove_account)
    if args.admin:
        draft.restricted = False
    elif args.restricted or any(changes) or args.create:
        draft.restricted = True
        try:
            draft.folders = [f for f in draft.folders if api_scope.real(f) not in {api_scope.real(r) for r in args.remove_folder}]
            for folder in args.add_folder:
                real = api_scope.real(folder)
                if not real.is_dir():
                    raise ValueError(_("'{path}' is not an existing directory").format(path=folder))
                draft.folders.append(str(real))
            removed = {int(c) for c in args.remove_conversation}
            draft.conversations = [c for c in draft.conversations if c not in removed]
            for raw in args.add_conversation:
                if storage.find_queue(int(raw)) is None:
                    raise ValueError(_("No conversation {id}.").format(id=raw))
                draft.conversations.append(int(raw))
        except ValueError as exc:
            print(exc)
            return 1
        draft.accounts = [a for a in draft.accounts if a not in {r.strip() for r in args.remove_account}]
        draft.accounts += [a.strip() for a in args.add_account]
        if args.create:
            draft.can_create = args.create == "on"
    device_rights.save(storage, device.id, draft.rights())
    _show_rights(storage, device)
    return 0


def _show_rights(storage, device) -> None:
    from ccc import device_rights

    rights = device_rights.load(storage, device.id)
    name = api_audit.clean(device.name, api.DEVICE_NAME_LENGTH)
    if rights.admin:
        print(_("{name}: admin — everything.").format(name=name))
        return
    print(_("{name}: restricted.").format(name=name))
    print("  " + _("Folders:") + " " + (", ".join(rights.folders) or "—"))
    names = {q.id: q.name for q in storage.list_queues()}
    print("  " + _("Conversations besides:") + " " + (", ".join(f"{c} {names.get(c, '?')}" for c in rights.conversations) or "—"))
    print("  " + _("Accounts:") + " " + (", ".join(a or _("as ccc was started") for a in rights.accounts) or "—"))
    print("  " + _("May start conversations:") + " " + (_("yes") if rights.can_create else _("no")))
