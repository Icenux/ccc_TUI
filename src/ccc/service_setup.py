"""`ccc setup` — register ccc with the system for the current user (#413): the systemd --user units (the daemon
`ccc.service`, the always-on TUI `ccc-tui.service`, with --api the API `ccc-api.service`), an entry with the
logo in the application menu, and a look at what ccc needs (tmux, Claude Code, systemd --user).

The same for every way ccc is installed by the user — a git checkout (bin/install.sh calls this), PyPI
(`uv tool install ccc-tui`, `pipx install ccc-tui`) or a virtualenv of one's own: the units run the ccc that
runs this (the `ccc` / `ccc-daemon` next to its Python). The system packages (.deb, Arch) bring their own units
in /usr/lib/systemd/user: there it only says how to turn them on.

`ccc setup --remove` takes away what it wrote (files marked by it, or by bin/install.sh before it); the
conversations, the database and the settings stay."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Callable

from ccc.folder_browse import short
from ccc.i18n import _

UNITS = ("ccc.service", "ccc-tui.service", "ccc-api.service")
ICON_SIZES = (16, 32, 48, 64, 128, 256, 512)
# What a file written here (or by bin/install.sh before `ccc setup`) says about itself.
MARKERS = ("Written by `ccc setup`", "bin/install.sh fills in", "X-ccc-setup=true")
OFFERED_KEY = "setup_offered"

Run = Callable[..., subprocess.CompletedProcess]


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def units_dir() -> Path:
    return config_home() / "systemd" / "user"


def commands() -> tuple[str, str]:
    """The `ccc` and `ccc-daemon` of this installation (next to its Python), else the ones on PATH."""
    found = []
    for name in ("ccc", "ccc-daemon"):
        own = Path(sys.executable).with_name(name)
        found.append(str(own) if own.exists() else shutil.which(name) or name)
    return found[0], found[1]


def _exec(path: str) -> str:
    """A path as a unit's / desktop entry's command: quoted, % escaped (systemd's specifiers)."""
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def render(template: str, ccc: str, daemon: str, prefix: str) -> str:
    text = (files("ccc") / "service" / template).read_text(encoding="utf-8")
    # A path with a space can't be one item of RequiresMountsFor's list: without it the unit only doesn't wait
    # for a late mount.
    mounts = f"RequiresMountsFor={prefix.replace('%', '%%')}" if not any(c.isspace() for c in prefix) else ""
    return (text.replace("@MOUNTS@", mounts).replace("@PREFIX@", prefix).replace("@CCC_DAEMON@", _exec(daemon))
            .replace("@CCC@", _exec(ccc)))


def _ours(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return any(marker in text for marker in MARKERS)


def installed_by_system() -> str | None:
    from ccc.updates import installed_by_system as kind

    return kind()


def system_units() -> bool:
    """A system package (or the administrator) installed ccc's units for every user."""
    return any((Path(d) / "ccc.service").exists() for d in ("/usr/lib/systemd/user", "/etc/systemd/user"))


def installed() -> bool:
    """ccc runs as a service here, or is set up to: its units are installed (by `ccc setup`, bin/install.sh
    or a system package)."""
    return (units_dir() / "ccc.service").exists() or system_units()


def systemd_available(run: Run = subprocess.run) -> bool:
    if not shutil.which("systemctl"):
        return False
    try:
        return run(["systemctl", "--user", "show-environment"], capture_output=True).returncode == 0
    except OSError:
        return False


def _distro() -> str:
    try:
        text = Path("/etc/os-release").read_text()
    except OSError:
        return ""
    fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    return " ".join(fields.get(k, "").strip('"') for k in ("ID", "ID_LIKE")).lower()


def install_hint(package: str) -> str:
    """How this system installs a package, as a command to copy."""
    distro = _distro().split()
    if any(d in distro for d in ("debian", "ubuntu")):
        return f"sudo apt install {package}"
    if any(d in distro for d in ("arch", "manjaro", "endeavouros")):
        return f"sudo pacman -S {package}"
    if any(d in distro for d in ("fedora", "rhel", "centos")):
        return f"sudo dnf install {package}"
    if any(d.startswith(("opensuse", "suse", "sles")) for d in distro):
        return f"sudo zypper install {package}"
    return _("install {package} with your package manager").format(package=package)


@dataclass(frozen=True)
class Missing:
    what: str
    fatal: bool  # nothing is set up without it
    hint: str


def missing(tui: bool, run: Run = subprocess.run, systemd: bool = True) -> list[Missing]:
    found = []
    if tui and not shutil.which("tmux"):
        found.append(Missing("tmux", True, _("the always-on TUI runs in tmux: {command} (or ccc setup --no-tui)")
                             .format(command=install_hint("tmux"))))
    if not shutil.which("claude"):
        found.append(Missing("claude", False, _("Claude Code: install it and log in before you queue prompts "
                                                "(https://code.claude.com)")))
    if systemd and not systemd_available(run):
        found.append(Missing("systemd --user", False,
                             _("no systemd --user here: the units are written, not turned on")))
    return found


def _command(path: str) -> str:
    """How to run `path`: its bare name when that is what PATH finds, else the path with ~."""
    name = Path(path).name
    found = shutil.which(name)
    if found and os.path.realpath(found) == os.path.realpath(path):
        return name
    return short(path)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def desktop_entry(ccc: str, out: Callable[[str], None]) -> None:
    """The application-menu entry with the logo, opening ccc in a terminal."""
    icons = files("ccc") / "icons"
    for size in ICON_SIZES:
        _write_bytes(data_home() / "icons" / "hicolor" / f"{size}x{size}" / "apps" / "ccc.png",
                     (icons / f"ccc-{size}.png").read_bytes())
    _write_bytes(data_home() / "icons" / "hicolor" / "scalable" / "apps" / "ccc.svg", (icons / "ccc.svg").read_bytes())
    entry = data_home() / "applications" / "ccc.desktop"
    _write(entry, render("ccc.desktop", ccc, "", ""))
    out(_("Wrote the menu entry {path}").format(path=short(entry)))


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def setup(*, tui: bool = True, api: bool = False, start: bool = True, systemd: bool = True,
          into: Path | None = None, run: Run = subprocess.run, out: Callable[[str], None] = print) -> int:
    """Write the units (and the menu entry), turn them on. 0 done, 1 something it needs is missing, 3 a system
    package brings the units itself."""
    kind = installed_by_system()
    if kind is not None:
        out(_("ccc came as a system package ({kind}): its units are installed already. Turn them on with: "
              "systemctl --user enable --now ccc ccc-tui").format(kind=kind))
        return 3
    problems = missing(tui and systemd, run, systemd)
    for problem in problems:
        out(("✖ " if problem.fatal else "! ") + f"{problem.what}: {problem.hint}")
    if any(p.fatal for p in problems):
        return 1
    ccc, daemon = commands()
    prefix = sys.prefix
    if into is None:
        desktop_entry(ccc, out)
    if not systemd:
        out(_("Done. Start the daemon with {daemon} and open ccc with {ccc}").format(daemon=_command(daemon), ccc=_command(ccc)))
        return 0
    folder = into or units_dir()
    units = ["ccc.service", *(["ccc-tui.service"] if tui else []), *(["ccc-api.service"] if api else [])]
    for unit in units:
        _write(folder / unit, render(unit, ccc, daemon, prefix))
        out(_("Wrote {path}").format(path=short(folder / unit)))
    if into is not None:
        out(_("Units written to {folder} only (systemd not touched).").format(folder=short(folder)))
        return 0
    if not systemd_available(run):
        return 0
    run(["systemctl", "--user", "daemon-reload"], capture_output=True)
    run(["systemctl", "--user", "enable", *(["--now"] if start else []), *units], capture_output=True)
    out((_("Started: {units}") if start else _("Enabled (not started): {units}")).format(units=" ".join(units)))
    user = os.environ.get("USER") or ""
    linger = run(["loginctl", "show-user", user, "-p", "Linger", "--value"], capture_output=True, text=True)
    if (linger.stdout or "").strip() != "yes":
        out(_("! linger is off — the services stop when you log out. Turn it on with: loginctl enable-linger {user}")
            .format(user=user))
    out(_("All set. Open ccc: {ccc}").format(ccc=_command(ccc)))
    return 0


def remove(run: Run = subprocess.run, out: Callable[[str], None] = print) -> int:
    """Take away the units and the menu entry written here; the data stays."""
    kind = installed_by_system()
    if kind is not None:
        out(_("ccc came as a system package ({kind}): remove it with the package manager.").format(kind=kind))
        return 3
    units = [u for u in UNITS if _ours(units_dir() / u)]
    if units and systemd_available(run):
        run(["systemctl", "--user", "disable", "--now", *units], capture_output=True)
    for unit in units:
        (units_dir() / unit).unlink()
        out(_("Removed {path}").format(path=short(units_dir() / unit)))
    if units and systemd_available(run):
        run(["systemctl", "--user", "daemon-reload"], capture_output=True)
    entry = data_home() / "applications" / "ccc.desktop"
    if entry.exists() and (_ours(entry) or "ccc" in entry.read_text(errors="replace")):
        entry.unlink()
        for size in ICON_SIZES:
            (data_home() / "icons" / "hicolor" / f"{size}x{size}" / "apps" / "ccc.png").unlink(missing_ok=True)
        (data_home() / "icons" / "hicolor" / "scalable" / "apps" / "ccc.svg").unlink(missing_ok=True)
        out(_("Removed the menu entry {path}").format(path=short(entry)))
    if not units and not entry.exists():
        out(_("Nothing of ccc setup was found here."))
    out(_("Your conversations, database and settings stay ({folder}).").format(
        folder=short(data_home() / "ccc")))
    return 0


def offer(storage, ask: Callable[[str], str] = input, run: Run = subprocess.run,
          out: Callable[[str], None] = print) -> None:
    """The first plain `ccc` without the services: offer to set them up — once."""
    if (installed() or installed_by_system() is not None or storage.get_setting(OFFERED_KEY)
            or not systemd_available(run) or not shutil.which("tmux")):
        return
    storage.set_setting(OFFERED_KEY, "1")
    out(_("ccc isn't set up as a service yet: with it, the daemon and ccc's window keep running in the "
          "background and start when you log in (systemd --user), and ccc gets an entry in the menu."))
    try:
        answer = ask(_("Set it up now (ccc setup)? [Y/n] ")).strip().lower()
    except EOFError:
        answer = "n"
    if answer in ("", "y", "yes", "a", "ano"):
        setup(run=run, out=out)
    else:
        out(_("Later, any time: ccc setup"))
