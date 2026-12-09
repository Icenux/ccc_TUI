"""ccc's own notifications (#268): everything the daemon tells Telegram / Discord is also kept in the database
(table `notifications`, ccc.notify.Notifier records it) and shown where you are:

- in ccc's window — ccc's own notification window in the corner (tui.notification_popup) and the
  Notifications view (I), over SSH too;
- on the desktop of the machine ccc runs on — `notify-send` (the daemon, DesktopDelivery) with ccc's own sound;
- in the terminal you are logged in from over SSH — an OSC 777 desktop notification the terminal on your
  computer shows (foot, kitty, WezTerm, Ghostty, Konsole, iTerm2 …), handed through ccc's tmux to it;
- anywhere else with `ccc notifications --follow` (help: settings.md).

Which kinds of message are kept is the "ccc" channel's choice (ccc.notify.category_states); each of the
places above can be switched off on its own (SWITCHES).

The sound (sounds/notify.wav) is ccc's own: made in LMMS (assets/sounds/notify.mmp), rendered by
assets/sounds/render_notify_sound.py."""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path

from ccc.i18n import N_, _

logger = logging.getLogger(__name__)

CHANNEL = "ccc"

TOAST_KEY = "notify_local_toast"
DESKTOP_KEY = "notify_local_desktop"
SOUND_KEY = "notify_local_sound"
TERMINAL_KEY = "notify_local_terminal"
# (setting, label, what it does); every one is on until switched off.
SWITCHES = (
    (TOAST_KEY, N_("In ccc's window"), N_("ccc's own notification window in the corner of ccc")),
    (DESKTOP_KEY, N_("On this computer's desktop"), N_("a system notification where ccc runs (notify-send)")),
    (SOUND_KEY, N_("Sound"), N_("ccc's own sound with the desktop notification")),
    (TERMINAL_KEY, N_("In the terminal over SSH"), N_("your terminal shows a notification on your computer")),
)

POLL_SECONDS = 2.0
TITLE_CHARS = 60
BODY_CHARS = 400


def switch(storage, key: str) -> bool:
    return (storage.get_setting(key) or "on") != "off"


def set_switch(storage, key: str, on: bool) -> None:
    storage.set_setting(key, "on" if on else "off")


def sound_path() -> Path:
    return Path(str(files("ccc").joinpath("sounds", "notify.wav")))


def title(category: str) -> str:
    """"ccc · Needs you" — the kind of message after ccc's name."""
    from ccc.notify import CATEGORIES

    label = next((label for key, label, _hint, _default in CATEGORIES if key == category), None)
    return f"ccc · {_(label)}" if label else "ccc"


def urgent(category: str) -> bool:
    from ccc.notify import CAT_ATTENTION, CAT_SECURITY

    return category in (CAT_ATTENTION, CAT_SECURITY)


# --- the desktop of the machine ccc runs on ----------------------------------------------------------------------


def desktop_available(env: dict | None = None) -> bool:
    """notify-send is installed and there is a session bus to send it on (a desktop is logged in)."""
    env = os.environ if env is None else env
    if not shutil.which("notify-send"):
        return False
    return bool(env.get("DBUS_SESSION_BUS_ADDRESS")) or Path(f"/run/user/{os.getuid()}/bus").exists()


def _icon() -> str:
    """ccc's icon by name when it is installed into the icon theme (the packages and bin/install.sh do that)."""
    for base in (Path.home() / ".local/share/icons/hicolor", Path("/usr/share/icons/hicolor")):
        if (base / "scalable/apps/ccc.svg").exists() or (base / "48x48/apps/ccc.png").exists():
            return "ccc"
    return ""


def show_desktop(heading: str, text: str, critical: bool = False, run=subprocess.run) -> bool:
    command = ["notify-send", "--app-name=ccc", f"--urgency={'critical' if critical else 'normal'}"]
    icon = _icon()
    if icon:
        command.append(f"--icon={icon}")
    command += ["--", heading[:TITLE_CHARS], text[:BODY_CHARS]]
    env = dict(os.environ)
    bus = Path(f"/run/user/{os.getuid()}/bus")
    if not env.get("DBUS_SESSION_BUS_ADDRESS") and bus.exists():
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"  # a service started before the desktop has none
    try:
        return run(command, capture_output=True, timeout=10, env=env).returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("desktop notification failed (%s)", type(exc).__name__)
        return False


def player_command(path: Path) -> list[str] | None:
    """The first sound player there is: PipeWire, PulseAudio, ALSA."""
    for name, *args in (("pw-play",), ("paplay",), ("aplay", "-q")):
        if shutil.which(name):
            return [name, *args, str(path)]
    return None


def play_sound(spawn=subprocess.Popen) -> bool:
    """ccc's sound, without waiting for it to end."""
    command = player_command(sound_path())
    if command is None:
        return False
    try:
        spawn(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError as exc:
        logger.warning("playing the notification sound failed (%s)", type(exc).__name__)
        return False


class DesktopDelivery:
    """The daemon's part: each notification recorded since it started onto the desktop, once."""

    def __init__(self, storage, show=show_desktop, sound=play_sound, available=desktop_available):
        self.storage = storage
        self.show = show
        self.sound = sound
        self.available = available
        self.last = storage.last_notification_id()

    def tick(self) -> list[dict]:
        """What it showed now."""
        new = self.storage.list_notifications(after=self.last)
        if not new:
            return []
        self.last = new[-1]["id"]
        if not switch(self.storage, DESKTOP_KEY) or not self.available():
            return []
        for row in new:
            self.show(title(row["category"]), row["text"], urgent(row["category"]))
        if switch(self.storage, SOUND_KEY):
            self.sound()  # once for a few at once
        return new


# --- the terminal you are logged in from ---------------------------------------------------------------------------

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _plain(text: str, limit: int) -> str:
    """One line without control characters: nothing in a notification can end the escape sequence early."""
    return _CONTROL.sub(" ", text).strip()[:limit]


def osc_notification(heading: str, text: str) -> str:
    """OSC 777 ("notify;title;body"): the title must not hold the ';' that ends it."""
    return f"\x1b]777;notify;{_plain(heading, TITLE_CHARS).replace(';', ',')};{_plain(text, BODY_CHARS)}\x1b\\"


def tmux_passthrough(sequence: str) -> str:
    """For tmux to hand on to the terminal (allow-passthrough): wrapped in DCS, every ESC doubled."""
    return "\x1bPtmux;" + sequence.replace("\x1b", "\x1b\x1b") + "\x1b\\"


def over_ssh(env: dict) -> bool:
    return any(env.get(name) for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"))


def _environ(pid: int) -> dict:
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return {}
    pairs = (item.split(b"=", 1) for item in raw.split(b"\0") if b"=" in item)
    return {key.decode(errors="replace"): value.decode(errors="replace") for key, value in pairs}


def remote_client_attached(client_pids: list[int], environ=_environ) -> bool:
    """One of ccc's tmux clients was started over SSH: its terminal is on another computer."""
    return any(over_ssh(environ(pid)) for pid in client_pids)
