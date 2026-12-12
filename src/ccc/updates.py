"""ccc updating itself: is there a newer release on GitHub, and apply it.

The same rule as the Android app's (ccc.releases): a new version is the
repository's latest release — tag `X.Y.Z` — with the ccc artifact
(`ccc.tar.gz`) attached, and it is newer by number than what runs here.
A ccc that has no version (a checkout or build made by hand, "0.0.0-dev")
takes the newest tag its checkout contains as its version.

Looking is harmless (one request to GitHub, no token); applying runs only
on a yes — in the TUI's Update window or from the phone:
- ccc as a git checkout (bin/install.sh, the usual way): the release's tag
  is fetched and the checkout fast-forwarded to it — only on main, clean,
  with nothing of its own, while no task runs — then the install script
  runs again and the services restart;
- ccc installed from the system package (.deb, the Arch package or the RPM): the package manager updates
  it (`apt upgrade` with the Icenux APT repository, `pacman -Syu` with the Icenux pacman repository, `dnf upgrade` /
  `zypper update` with the Icenux RPM repository); ccc only tells that there is a
  newer release and never touches /usr itself;
- ccc installed from PyPI as a tool (`uv tool install ccc-tui`, `pipx install ccc-tui`): the same tool
  installs the release's version from PyPI (tool_kind(), tool_command());
- ccc installed as a package some other way (pip into a virtualenv): the release's `ccc.tar.gz` is
  downloaded and pip-installed into the environment ccc runs from.

The result of the last look is kept in the `update_state` setting (JSON),
so every reader — the TUI, the API, the daemon's notice — sees the same.
Applying only starts the install (it restarts the very processes that asked
for it): the installer leaves its exit code in `update.result` next to
`update.log`, and the state says "installed" only once that is 0 — a failed
install stays an update to do, with the failure told (install_failure()).
The daemon looks every CHECK_SECONDS (check_enabled(): Settings), and tells
Telegram / Discord once when an install failed (untold_failure())."""
from __future__ import annotations

import functools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta
from pathlib import Path

from ccc import __version__, heartbeat, releases
from ccc.i18n import _
from ccc.instance import PROJECT_DIR
from ccc.models import QueueStatus

STATE_KEY = "update_state"
CHECK_KEY = "update_check"  # "" = on, "off"
BRANCH = "main"
REMOTE = "origin"
CHECK_SECONDS = 24 * 3600.0  # once a day (#306)
FETCH_TIMEOUT = 40
UNITS = ("ccc.service", "ccc-tui.service", "ccc-api.service")
# Never restarted by systemctl (#447): its restart ends ccc's tmux session, and with it the terminal you look at ccc
# in — the old TUI was gone and no new one came. The TUI quits by itself instead (tui.app.restart_if_upgraded, or at
# once when you restart from it); the loop in its tmux session starts the new one a second later, in the same window.
TUI_UNIT = "ccc-tui.service"


def _restart_line(units: list[str]) -> str:
    """The end of a shell line that restarts `units`, the TUI's left out (TUI_UNIT); "" when none is left."""
    restarted = [unit for unit in units if unit != TUI_UNIT]
    return " && systemctl --user restart " + " ".join(restarted) if restarted else ""
NOTES_LINES = 12
# An install that left no result after this long did not finish (the machine went down, the installer was killed).
INSTALL_TIMEOUT = timedelta(minutes=15)
UNFINISHED = "unfinished"  # UpdateState.install_error of such an install; otherwise the installer's exit code


@dataclass
class UpdateState:
    checked_at: str | None = None
    installed: str | None = None  # the version running here
    version: str | None = None  # the newer release, if there is one
    tag: str | None = None  # its git tag as published (`0.2.0` or `v0.2.0`)
    url: str | None = None  # its ccc.tar.gz
    notes: str = ""  # the release's text
    error: str | None = None
    # The version already told to Telegram / Discord, so it's said once.
    notified_version: str | None = None
    # The install apply() started: its version and when — kept until it is known to have worked (the installer's
    # result, or that version running here). install_error: it is known to have failed — the exit code, or
    # UNFINISHED; the update is still to do then.
    installing: str | None = None
    installing_since: str | None = None
    install_error: str | None = None
    # The failed install already told to Telegram / Discord (its installing_since), so it's said once.
    failure_notified: str | None = None

    @property
    def available(self) -> bool:
        return self.version is not None

    @property
    def install_running(self) -> bool:
        """An install was started and nothing is known of its outcome yet."""
        return self.installing is not None and self.install_error is None

    # What the API (and the Android app, which shows them) has always called these.
    @property
    def behind(self) -> int:
        return 1 if self.available else 0

    @property
    def remote_head(self) -> str | None:
        return self.version

    @property
    def commits(self) -> list[str]:
        """The first lines of the release notes, for the app's list — led by the failure of the last install,
        when there is one: the app shows these lines, so it says there what went wrong."""
        failure = install_failure(self) if self.available else None
        return ([failure] if failure else []) + self.notes_lines()[:NOTES_LINES]

    def notes_lines(self) -> list[str]:
        return [line.rstrip() for line in self.notes.splitlines() if line.strip()]


def _stored(storage) -> UpdateState:
    try:
        stored = json.loads(storage.get_setting(STATE_KEY) or "{}")
        known = {f.name for f in fields(UpdateState)}
        return UpdateState(**{k: v for k, v in stored.items() if k in known})
    except (ValueError, TypeError, AttributeError):
        return UpdateState()


def load(storage) -> UpdateState:
    """The last look, with what is known of an install started since (_settle); an update it found that is not
    newer than the ccc running now is no update any more (#348): ccc was updated since — by pacman, apt,
    `git pull` — not through its own Update window."""
    state = _settle(storage, _stored(storage))
    running = running_version()
    if state.installing and _reached(state.installing, running):
        # That version runs here: however the install ended, there is nothing left to say about it.
        state.installing = state.installing_since = state.install_error = None
    return _not_behind(state, running)


def _reached(version: str, running: str) -> bool:
    """The ccc running here (`running`) is `version` or newer."""
    return bool(releases.parse_version(running)) and not releases.is_newer(version, running)


def _result_path(storage) -> Path:
    return Path(storage.db_path).parent / "update.result"


def _install_result(storage, version: str) -> int | None:
    """The exit code the installer of `version` left (_reporting); None while there is none."""
    try:
        code, *of = _result_path(storage).read_text().split()
        return int(code) if of == [version] else None
    except (OSError, ValueError):
        return None


def _settle(storage, state: UpdateState, now: datetime | None = None) -> UpdateState:
    """`state` with the outcome of the install it says is running, as far as it is known: the installer's
    result — 0: that version is installed, the update is done; anything else: it failed, the update is still
    to do — or, with no result for too long, an install that never finished."""
    if not state.install_running:
        return state
    code = _install_result(storage, state.installing)
    if code == 0:
        state.installed = state.installing
        state.installing = state.installing_since = None
        return _not_behind(state, state.installed)
    if code is not None:
        state.install_error = str(code)
        return state
    try:
        started = datetime.fromisoformat(state.installing_since or "")
    except ValueError:
        started = None
    if started is None or (now or datetime.now()) - started > INSTALL_TIMEOUT:
        state.install_error = UNFINISHED
    return state


def install_failure(state: UpdateState) -> str | None:
    """The failure of the last install, in words for the user; None when none failed."""
    if not state.install_error:
        return None
    if state.install_error == UNFINISHED:
        return _("Installing ccc {version} did not finish — see update.log; ccc was not updated.").format(
            version=state.installing)
    return _("Installing ccc {version} failed (exit code {code}) — see update.log; ccc was not updated.").format(
        version=state.installing, code=state.install_error)


def untold_failure(storage) -> str | None:
    """install_failure() of the last install when Telegram / Discord have not heard of it yet (the daemon's
    notice, see failure_told); None when there is none or it was told. Like the Update window: only while
    that update is still to do."""
    state = load(storage)
    if not state.available or state.failure_notified == (state.installing_since or state.installing):
        return None
    return install_failure(state)


def failure_told(storage) -> None:
    """The failure untold_failure() gave was sent: remember which install it was."""
    state = _stored(storage)
    state.failure_notified = state.installing_since or state.installing
    save(storage, state)


def _not_behind(state: UpdateState, running: str) -> UpdateState:
    """`state` without its update when that is `running` or older. A ccc that has no version (0.0.0-dev) can't
    compare, and check() never finds an update for it anyway."""
    if state.version and releases.parse_version(running) and not releases.is_newer(state.version, running):
        state.version = state.tag = state.url = None
        state.notes = ""
    return state


def _version_changed(state: UpdateState) -> bool:
    """The last look was made by another version of ccc than the one running now: it was updated since."""
    running = running_version()
    return bool(state.installed and releases.parse_version(running) and state.installed != running)


def seconds_until_next_check(storage, now: datetime | None = None) -> float:
    """How long until the daily look is due: CHECK_SECONDS after the last
    one (also across daemon restarts), 0 when there was none or when another
    version of ccc made it (ccc was updated since: look again, #348)."""
    state = load(storage)
    checked_at = state.checked_at
    if not checked_at or _version_changed(state):
        return 0.0
    try:
        elapsed = ((now or datetime.now()) - datetime.fromisoformat(checked_at)).total_seconds()
    except ValueError:
        return 0.0
    return max(0.0, CHECK_SECONDS - elapsed)


def save(storage, state: UpdateState) -> None:
    storage.set_setting(STATE_KEY, json.dumps(asdict(state)))


def check_enabled(storage) -> bool:
    return storage.get_setting(CHECK_KEY) != "off"


def _git(repo: Path, *args: str, timeout: float = 15) -> subprocess.CompletedProcess:
    # Never ask for a password: a fetch that needs one fails.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true", "LC_ALL": "C"}
    # --no-optional-locks: a look (status) never takes the checkout's index.lock — a git killed at its timeout
    # would leave it behind, and every git in that checkout would then fail until someone removed it.
    return subprocess.run(["git", "--no-optional-locks", "-C", str(repo), *args], capture_output=True, text=True,
                          timeout=timeout, env=env)


def is_checkout(repo: Path = PROJECT_DIR) -> bool:
    """ccc runs from a git checkout made by bin/install.sh (not from site-packages)."""
    return (repo / ".git").exists() and (repo / "bin" / "install.sh").is_file()


def installed_by_system() -> str | None:
    """How the system package manager installed ccc ("deb", "pacman" or "rpm"), None when it did not:
    the package ships /usr/lib/ccc/install-kind next to its virtualenv."""
    try:
        return (Path(sys.prefix).parent / "install-kind").read_text().strip() or None
    except OSError:
        return None


DISTRIBUTION = "ccc-tui"  # the name on PyPI (pyproject.toml)


def tool_kind(prefix: Path | None = None) -> str | None:
    """"uv" / "pipx" when ccc runs from an environment that tool made (each leaves its record in it), else None."""
    prefix = Path(sys.prefix) if prefix is None else prefix
    if (prefix / "uv-receipt.toml").is_file():
        return "uv"
    if (prefix / "pipx_metadata.json").is_file():
        return "pipx"
    return None


def _tool(name: str) -> str | None:
    """The tool's command; the updater may run where ~/.local/bin isn't on PATH (a systemd unit)."""
    found = shutil.which(name)
    if found:
        return found
    local = Path.home() / ".local" / "bin" / name
    return str(local) if local.exists() else None


def tool_command(kind: str, version: str, units: list[str]) -> str | None:
    """The shell line that has uv / pipx install `version` of ccc-tui from PyPI, then restarts; None when the
    tool isn't to be found."""
    tool = _tool(kind)
    if tool is None:
        return None
    spec = shlex.quote(f"{DISTRIBUTION}=={version}")
    line = (f"{shlex.quote(tool)} tool install --force {spec}" if kind == "uv"
            else f"{shlex.quote(tool)} install --force {spec}")
    line += _restart_line(units)
    return line


def installed_version(repo: Path = PROJECT_DIR) -> str:
    """The version of the ccc running here: the one stamped into the
    package by the release build, else — a checkout — its newest tag; a
    version that is not a number ("0.0.0-dev") never asks for an update."""
    if releases.parse_version(__version__):
        return __version__
    if is_checkout(repo):
        try:
            tag = _git(repo, "describe", "--tags", "--abbrev=0", "--match", "[0-9]*", "HEAD").stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            tag = ""
        if releases.parse_version(tag):
            return tag
    return __version__


@functools.cache
def running_version() -> str:
    """installed_version() for display, looked up once (the services restart on an update)."""
    return installed_version()


def check(storage, repo: Path = PROJECT_DIR, latest=releases.latest) -> UpdateState:
    """Ask GitHub for the latest release and compare with this ccc; the
    outcome is saved (an error as well — "can't look" is something to show)."""
    previous = load(storage)
    installed = installed_version(repo)
    if previous.installing and previous.installed and installed == previous.installing:
        # A checkout is moved to the release before its install script runs: until that install is known to have
        # worked, what is installed here is still the version before it — and the release is still to install.
        installed = previous.installed
    state = UpdateState(checked_at=datetime.now().isoformat(timespec="seconds"), installed=installed,
                        notified_version=previous.notified_version, installing=previous.installing,
                        installing_since=previous.installing_since, install_error=previous.install_error,
                        failure_notified=previous.failure_notified)
    try:
        release = latest()
        if release and releases.is_newer(release.version, installed):
            state.version, state.tag, state.url = release.version, release.tag, release.url
            state.notes = release.notes
    except OSError as exc:
        # Only the kind of failure: the message may name a URL.
        state.error = type(getattr(exc, "reason", None) or exc).__name__
    save(storage, state)
    return state


def refusal(storage, repo: Path = PROJECT_DIR) -> str | None:
    """Why an update can't be applied now, in words for the user; None when it can."""
    state = load(storage)
    if state.install_running:
        return _("ccc {version} is being installed — ccc restarts when that is done.").format(
            version=state.installing)
    try:
        branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() if is_checkout(repo) else BRANCH
        if branch != BRANCH:
            return _("The checkout is on branch “{branch}”, not {main}.").format(branch=branch, main=BRANCH)
        if is_checkout(repo):
            if _git(repo, "status", "--porcelain", "--untracked-files=no").stdout.strip():
                return _("The checkout has uncommitted changes.")
            ahead = _git(repo, "rev-list", "--count", f"{REMOTE}/{BRANCH}..HEAD").stdout.strip()
            if ahead not in ("", "0"):
                return _("The checkout has commits that aren't on {remote}/{main}.").format(remote=REMOTE, main=BRANCH)
    except (OSError, subprocess.TimeoutExpired):
        return _("git can't be run in the ccc checkout.")
    return running_task_reason(storage)


def running_task_reason(storage) -> str | None:
    """Why ccc must not restart now: a task is running and the restart would stop it; None when it may."""
    running = [q.name for q in storage.list_queues() if q.status == QueueStatus.RUNNING and not q.archived]
    if running:
        return _("A task is running ({names}) — the restart would stop it.").format(names=", ".join(running[:3]))
    return None


def version_on_disk() -> str | None:
    """The version of the ccc files installed now (an upgrade of the package replaces them under a
    running ccc): read from the package's own __init__.py, not from the loaded module."""
    try:
        text = (Path(__file__).resolve().parent / "__init__.py").read_text()
    except OSError:
        return None
    found = re.search(r'^__version__ = "([^"]+)"', text, re.M)
    return found.group(1) if found else None


# The exit code of a ccc service that quits because it was upgraded under itself: not 0, so systemd's
# Restart=on-failure starts it again — on the new code (EX_TEMPFAIL).
UPGRADED_EXIT = 75


def upgraded_under_me(loaded: str | None = None, disk: str | None = None) -> bool:
    """The package was upgraded under this running process: the files on disk are another release than
    the code it loaded, so it must restart to run the new one (an upgrade by pacman / apt restarts
    nothing by itself). A checkout or a build by hand (0.0.0-dev) never."""
    loaded = loaded or __version__
    disk = disk or version_on_disk()
    return bool(disk and releases.parse_version(disk) and releases.parse_version(loaded) and disk != loaded)


def under_systemd() -> bool:
    """Run by systemd (it sets INVOCATION_ID): a service that quits with UPGRADED_EXIT comes back."""
    return bool(os.environ.get("INVOCATION_ID"))


def restart_needed(storage) -> bool:
    """ccc was upgraded under its own running processes: the installed files are a different version
    than the TUI / API running here or the daemon (it stamps its version with every heartbeat).
    A checkout or a build by hand has no version (0.0.0-dev) and never asks."""
    disk = version_on_disk()
    if not disk or not releases.parse_version(disk):
        return False
    running = {__version__, storage.get_setting(heartbeat.VERSION_KEY) or disk}
    return running != {disk}


def running_units() -> list[str]:
    """The ccc systemd user units to restart: the ones active now, and the ones enabled but not running
    (an API killed by the OOM killer, or one that did not come up after a reboot, must not stay dead because
    an update only restarted what happened to be alive — `restart` starts a stopped unit too). The package's
    units live in /usr/lib/systemd/user, a checkout's in ~/.config/systemd/user — either way systemd knows them."""
    wanted = []
    for unit in UNITS:
        try:
            if any(subprocess.run(["systemctl", "--user", verb, "--quiet", unit], capture_output=True,
                                  timeout=10).returncode == 0 for verb in ("is-active", "is-enabled")):
                wanted.append(unit)
        except (OSError, subprocess.TimeoutExpired):
            return []
    return wanted


def restart(storage, spawn=None, units=None) -> tuple[bool, str]:
    """Restart ccc's services (after an upgrade of the package). Only while no task runs: the restart
    would stop it. The conversations (their own tmux server) keep running."""
    reason = running_task_reason(storage)
    if reason:
        return False, reason
    active = [unit for unit in (units or running_units)() if unit != TUI_UNIT]
    if not active:
        return False, _("No ccc service is running under systemd — restart ccc by hand.")
    (spawn or spawn_install)("systemctl --user restart " + " ".join(active), _log_path(storage))
    return True, _("ccc is restarting.")


def installed_units() -> list[str]:
    """The ccc systemd user units this checkout was installed with."""
    folder = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"
    return [unit for unit in UNITS if (folder / unit).exists()]


def install_command(units: list[str], repo: Path = PROJECT_DIR) -> str:
    """The shell line after the pull: the install script (the same options
    this checkout was installed with, not starting anything), then the
    units restarted — `enable --now` leaves running ones on the old code."""
    flags = ["--no-start"]
    if "ccc-tui.service" not in units:
        flags.append("--no-tui")
    if "ccc-api.service" in units:
        flags.append("--api")
    if not units:
        flags = ["--no-systemd"]
    line = f"{shlex.quote(str(repo / 'bin' / 'install.sh'))} {' '.join(flags)}"
    line += _restart_line(units)
    return line


def package_command(artifact: Path, units: list[str]) -> str:
    """The shell line for ccc installed as a package: pip-install the
    release's artifact into the environment ccc runs from, then restart."""
    python = shlex.quote(sys.executable)
    line = f"{python} -m pip install --quiet --upgrade {shlex.quote(str(artifact))}"
    if _old_distribution():
        # Older ccc called its distribution "ccc": removed first, it would otherwise take files of ccc-tui with it
        # whenever it is uninstalled.
        line = f"{python} -m pip uninstall --quiet --yes ccc && {line}"
    line += _restart_line(units)
    return line


def _old_distribution() -> bool:
    from importlib import metadata

    try:
        metadata.distribution("ccc")
    except metadata.PackageNotFoundError:
        return False
    return True


def spawn_install(command: str, log: Path) -> None:
    """Run `command` outside this process: the restart stops the TUI /
    daemon / API that asked for it. In its own transient unit when systemd
    has one (its cgroup isn't the restarted unit's), else detached."""
    # Braces: all of `command` (it may be several, `a; b`) goes to the log, not only its last part.
    script = f"{{ {command}\n}} >> {shlex.quote(str(log))} 2>&1"
    if shutil.which("systemd-run") and subprocess.run(
            ["systemctl", "--user", "show-environment"], capture_output=True).returncode == 0:
        subprocess.Popen(["systemd-run", "--user", "--collect", "--quiet", "--unit", "ccc-update", "bash", "-c", script],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(["bash", "-c", script], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _reporting(command: str, result: Path, version: str) -> str:
    """`command` as a shell line that leaves its exit code in `result` when it ends (with the version it
    installed; written whole or not at all) — how the outcome of an install that restarts the processes
    which started it is known afterwards (_settle)."""
    part, whole = shlex.quote(f"{result}.part"), shlex.quote(str(result))
    return (f"( {command} ); code=$?; echo \"$code\" {shlex.quote(version)} > {part} && mv {part} {whole}; "
            "exit $code")


def _move_checkout(repo: Path, tag: str) -> str | None:
    """Fetch the release's tag and fast-forward the checkout to it; None when
    done, else why not (nothing is changed then)."""
    fetched = _git(repo, "fetch", "--quiet", REMOTE, BRANCH, f"refs/tags/{tag}:refs/tags/{tag}", timeout=FETCH_TIMEOUT * 3)
    if fetched.returncode != 0:
        return (fetched.stderr.strip().splitlines() or ["git fetch failed"])[0][:200]
    # Only a release that is part of main, and only forward from here.
    if (_git(repo, "merge-base", "--is-ancestor", tag, f"{REMOTE}/{BRANCH}").returncode != 0
            or _git(repo, "merge-base", "--is-ancestor", "HEAD", tag).returncode != 0):
        return _("The release {tag} can't be reached from this checkout by a fast-forward of {main}.").format(
            tag=tag, main=BRANCH)
    merged = _git(repo, "merge", "--ff-only", "--quiet", tag, timeout=FETCH_TIMEOUT * 3)
    if merged.returncode != 0:
        return (merged.stderr.strip().splitlines() or ["git merge failed"])[0][:200]
    return None


def verify_artifact(artifact: Path, url: str, download=releases.download) -> str | None:
    """Compare the downloaded artifact with the SHA-256 its own release gives for it: `<artifact>.sha256` next to
    it (the release workflow attaches it), else the release's SHA256SUMS — both fetched from the same release.
    None when it may be installed, else why not, in words for the user. An artifact without a checksum is
    refused as one that doesn't match: only the newest release is ever installed (check() asks for
    `releases/latest`), and every release made since the workflow attaches the checksum has one. A refused
    artifact is removed, so nothing can install it by mistake."""
    name = releases.asset_name(url)
    sources = (releases.checksum_url(url), releases.checksums_url(url))
    listings = [artifact.with_name(releases.asset_name(source)) for source in sources]
    for listing in listings:
        listing.unlink(missing_ok=True)  # one left by an earlier update must not vouch for this artifact
    expected = None
    for source, listing in zip(sources, listings, strict=True):
        try:
            download(source, listing)
            expected = releases.parse_checksums(listing.read_text(errors="replace"), name)
        except OSError:
            continue  # the release has none (404), or it can't be fetched: no checksum to compare with
        if expected is not None:
            break
    if expected is None:
        artifact.unlink(missing_ok=True)
        return _("The release gives no checksum for {name} — nothing was installed.").format(name=name)
    if releases.sha256_of(artifact) != expected:
        artifact.unlink(missing_ok=True)
        return _("The downloaded update does not match its checksum — nothing was installed.")
    return None


def apply(storage, repo: Path = PROJECT_DIR, spawn=spawn_install, units=installed_units,
          latest=releases.latest, download=releases.download) -> tuple[bool, str]:
    """Move to the new release and restart. (True, message) once the install is on its way — whether it
    worked is known only when the installer ends (see _settle: load() tells); (False, why) when not —
    nothing is changed then."""
    state = check(storage, repo, latest)
    if state.error:
        return False, _("Can't look for the update: {error}").format(error=state.error)
    if not state.available:
        return False, _("ccc is up to date.")
    kind = installed_by_system()
    if kind == "pacman":
        return False, _("ccc was installed from a system package — update it with: sudo pacman -Syu")
    if kind == "rpm":
        return False, _("ccc was installed from a system package — update it with: sudo dnf upgrade (openSUSE: sudo zypper update)")
    if kind:
        return False, _("ccc was installed from a system package — update it with: sudo apt update && sudo apt upgrade")
    checkout = is_checkout(repo)
    if checkout:
        # The "commits that aren't on origin/main" test compares with a fresh main.
        try:
            _git(repo, "fetch", "--quiet", REMOTE, BRANCH, timeout=FETCH_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            pass
    reason = refusal(storage, repo)
    if reason:
        return False, reason
    log = _log_path(storage)
    try:
        tool = None if checkout else tool_kind()
        if checkout:
            failed = _move_checkout(repo, state.tag or state.version)
            if failed:
                return False, failed
            command = install_command(units(), repo)
        elif tool:
            command = tool_command(tool, state.version, units())
            if command is None:
                return False, _("ccc was installed with {tool}, which isn't to be found now.").format(tool=tool)
        else:
            artifact = log.parent / "update" / releases.ASSET
            download(state.url, artifact)
            failed = verify_artifact(artifact, state.url, download)
            if failed:
                return False, failed
            command = package_command(artifact, units())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, _("The update failed: {error}").format(error=type(exc).__name__)
    result = _result_path(storage)
    result.unlink(missing_ok=True)  # an earlier install's
    spawn(_reporting(command, result, state.version), log)
    # Not "installed" yet: the update stays what the last look found until the installer says it worked.
    state.installing, state.install_error = state.version, None
    state.installing_since = datetime.now().isoformat(timespec="seconds")
    state.notified_version = state.version  # no "update available" notice for the version being installed
    save(storage, state)
    return True, _("Installing ccc {head} — ccc restarts when that is done.").format(head=state.version)


def _log_path(storage) -> Path:
    return Path(storage.db_path).parent / "update.log"


def notice(state: UpdateState) -> str:
    """The message for Telegram / Discord."""
    lines = [_("⬆️ ccc update available: {version} (installed: {installed}).").format(
        version=state.version, installed=state.installed)]
    lines += [f"• {line}" for line in state.notes_lines()[:5]]
    lines.append(_("Update it in ccc (Update window) or from the phone."))
    return "\n".join(lines)
