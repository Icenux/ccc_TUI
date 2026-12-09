"""`ccc connect SERVER` — on your computer: logs in to the server ccc runs on and opens ccc there, the same as
`ssh -t SERVER ccc`, and also lends the server this computer's sound server (PipeWire / PulseAudio) for as long
as you are logged in, so ccc's notification sound plays here (#268, ccc.local_notify: the daemon plays it on
every forwarded socket). Nothing to set up: no ~/.ssh/config, no service.

The socket on the server is /tmp/ccc-sound-<user there>-<this computer>-<pid>.sock: a name of its own for each
login, so one left behind by a login that ended never stands in the way (the daemon removes those)."""
from __future__ import annotations

import argparse
import os
import re
import shlex
import socket
import sys
from pathlib import Path

from ccc.i18n import _

# What runs on the server: ccc in the user's login shell, so a ccc in ~/.local/bin is found.
REMOTE = 'exec "$SHELL" -lc {command}'


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "connect",
        help=_("On your computer: log in to the server ccc runs on and open ccc, with ccc's sound here"),
    )
    parser.add_argument("server", help=_("the server, as for ssh (user@host or a Host from ~/.ssh/config)"))
    parser.add_argument("ssh_args", nargs=argparse.REMAINDER,
                        help=_("anything after -- goes to ssh as it is (e.g. -- -p 2222)"))


def local_sound_socket(env: dict | None = None) -> Path | None:
    """This computer's PulseAudio socket (PipeWire offers the same one, pipewire-pulse)."""
    env = os.environ if env is None else env
    server = env.get("PULSE_SERVER", "")
    if server.startswith("unix:"):
        path = Path(server[len("unix:"):])
    else:
        runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        path = Path(runtime) / "pulse" / "native"
    return path if path.is_socket() else None


def _name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", text)[:40] or "pc"


def ssh_command(server: str, ssh_args: list[str], sound: Path | None, host: str, pid: int) -> list[str]:
    command = ["ssh", "-t"]
    if sound is not None:
        # %r: the user on the server (ssh fills it in). A forward that fails must not stop the login.
        remote = f"/tmp/ccc-sound-%r-{_name(host)}-{pid}.sock"
        command += ["-o", f"RemoteForward {remote} {sound}", "-o", "ExitOnForwardFailure=no"]
    args = ssh_args[1:] if ssh_args[:1] == ["--"] else ssh_args
    command += [*args, server, REMOTE.format(command=shlex.quote("ccc"))]
    return command


def run(args: argparse.Namespace, execvp=os.execvp) -> int:
    sound = local_sound_socket()
    if sound is None:
        print(_("No PipeWire / PulseAudio here: ccc opens without its sound on this computer."), file=sys.stderr)
    command = ssh_command(args.server, args.ssh_args, sound, socket.gethostname(), os.getpid())
    try:
        execvp(command[0], command)
    except OSError:
        print(_("ssh is not installed."), file=sys.stderr)
        return 1
    return 0
