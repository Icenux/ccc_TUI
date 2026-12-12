"""Interactive Claude Code processes that ccc itself runs for
remote-control conversations: one tmux session per conversation on a
dedicated tmux server, so the conversation can also be driven from the
Claude mobile app / claude.ai while ccc types queued prompts in.

Headless `claude -p` can't do this — it silently ignores --remote-control
(verified), because remote control needs a long-lived process.
"""
from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import time
from dataclasses import dataclass

from ccc import images, mcp_servers, plugins, profiles, session_choices, tmux, transcript
from ccc.i18n import _
from ccc.live_delivery import DeliveryResult
from ccc.models import DeliveryMode, Queue
from ccc.runner import SESSION_SELECTING_FLAGS

# Separate from the user's default tmux server and from the TUI's own one.
# Overridable (CCC_SESSIONS_SOCKET) so test runs never share it with the
# real conversations: server-wide options and key bindings live here.
TMUX_SOCKET = os.environ.get("CCC_SESSIONS_SOCKET", "ccc-sessions")

_REMOTE_URL_RE = re.compile(r"https://claude\.ai/code/session_[A-Za-z0-9]+")

# kill-session only sends SIGHUP; Claude shuts down gracefully but takes a
# few seconds. Wait this long before SIGTERM, then this long before SIGKILL.
STOP_GRACE_SECONDS = 10.0
STOP_TERM_SECONDS = 3.0


def _run(args: list[str], input_text: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(args, input=input_text, capture_output=True, text=True, timeout=10)


def _tmux(*args: str, input_text: str | None = None) -> subprocess.CompletedProcess:
    # ccc's own tmux (binary, socket, no user tmux.conf — plugins like
    # tmux-continuum would restore the user's own sessions into it), see ccc.tmux.
    return _run(tmux.command(TMUX_SOCKET, *args), input_text=input_text)


def target(queue_id: int) -> str:
    """The tmux session's name (for creating it)."""
    return f"q{queue_id}"


def exact(queue_id: int) -> str:
    """The session as a `-t` target. A plain name is a prefix match in tmux
    (`q1` would also hit `q12` while q1 is not running), so one conversation's
    keys could land in another; `=name:` is an exact match (#259)."""
    return f"={target(queue_id)}:"


def build_interactive_command(queue: Queue, has_transcript: bool, extra: list[str] | None = None) -> list[str]:
    agent = profiles.get(queue.profile)
    if agent is not None and agent.is_command:  # not Claude Code (#226): its flags do not apply
        from ccc import backends

        return backends.interactive_command(agent, queue.session_id, queue.project_path)
    first = list(queue.first_run_flags or [])
    if any(flag in first for flag in SESSION_SELECTING_FLAGS):
        session = first  # fork / from-PR: they pick the session themselves
    elif has_transcript:
        session = ["--resume", queue.session_id]
    else:
        session = ["--session-id", queue.session_id]
    # What the user set inside this conversation with /model and /remote-control wins over its launch flags (#430).
    choices = (session_choices.read(transcript.find_transcript_path(queue.session_id)) if has_transcript
               else session_choices.Choices())
    remote_on = (queue.delivery_mode == DeliveryMode.REMOTE_CONTROL if choices.remote_control is None
                 else choices.remote_control)
    remote = ["--remote-control", queue.name.lstrip("- \t") or "conversation"] if remote_on else []
    launch = plugins.resolve_flags(mcp_servers.resolve_flags(queue.launch_flags, queue.project_path, queue.profile), queue.profile) or []
    # The images sent in conversations (ccc.images): read without a question to approve.
    return ["claude", *session, *remote, *session_choices.apply(launch, choices), *images.launch_flags(), *(extra or [])]


def is_running(queue_id: int) -> bool:
    return _tmux("has-session", "-t", exact(queue_id)).returncode == 0


# The server is shown inside ccc's own tmux window (tui.cli_pane) through a
# nested client, so it must be invisible: no prefix (every key goes to
# Claude), no status bar, mouse wheel scrolls
# Claude's history. No key leaves it (#400): Claude Code stays on screen
# while its conversation is open; it goes when Claude ends.
# set-clipboard is pinned to "external" (only tmux itself may set the
# clipboard): "on" would let any text shown in the session (tool output,
# file contents) write the user's clipboard through an OSC 52 escape. Set
# explicitly, not left to the default, so a server started with another
# value is put back on every start.
# The detach key an earlier ccc bound (server option): unbound now (#400).
DETACH_OPTION = "@ccc-detach-key"
# tmux user-keys (see TRANSPARENT_OPTIONS): copy mode's copy and leave.
COPY_SEQUENCE = "\x1b[19991~"
CANCEL_SEQUENCE = "\x1b[19992~"
TRANSPARENT_OPTIONS: tuple[tuple[str, ...], ...] = (
    ("set-option", "-g", "prefix", "None"),
    ("set-option", "-g", "prefix2", "None"),
    ("set-option", "-g", "status", "off"),
    ("set-option", "-g", "mouse", "on"),
    ("set-option", "-g", "escape-time", "0"),
    # Claude Code asks for it (focus tracking).
    ("set-option", "-g", "focus-events", "on"),
    ("set-option", "-g", "set-clipboard", "external"),
    ("set-option", "-g", "default-terminal", "tmux-256color"),
    # Truecolor (terminal-features *:RGB) is in ccc's tmux.conf, at a fixed
    # index: appended here it added one more copy on every start.
    # tmux copy mode: letting go of the mouse copies into a paste buffer
    # and keeps the selection shown (and copy mode on); Ctrl+Shift+C copies
    # it and leaves copy mode; a click clears it. clipboard_bridge takes new
    # buffers — these and Claude Code's own copies — to your device's
    # clipboard.
    *[("bind-key", "-T", table, "MouseDragEnd1Pane", "send-keys", "-X", "copy-pipe-no-clear")
      for table in ("copy-mode", "copy-mode-vi")],
    *[("bind-key", "-T", table, "C-S-c", "send-keys", "-X", "copy-pipe-and-cancel")
      for table in ("copy-mode", "copy-mode-vi")],
    *[("bind-key", "-T", table, "MouseDown1Pane", "select-pane ; send-keys -X clear-selection")
      for table in ("copy-mode", "copy-mode-vi")],
    # ccc's embedded frame (tui.terminal_pane) talks to copy mode with two
    # sequences no terminal sends: COPY_SEQUENCE (its Ctrl+Shift+C when it
    # has no selection of its own) and CANCEL_SEQUENCE (before the first
    # key typed after a mouse selection, so the key reaches Claude, not copy
    # mode). Outside copy mode both do nothing — never Ctrl+C to Claude.
    ("set-option", "-s", "user-keys[0]", COPY_SEQUENCE),
    ("set-option", "-s", "user-keys[1]", CANCEL_SEQUENCE),
    ("bind-key", "-n", "User0", "if-shell", "-F", "#{pane_in_mode}", "send-keys -X copy-pipe-and-cancel", ""),
    ("bind-key", "-n", "User1", "if-shell", "-F", "#{pane_in_mode}", "send-keys -X cancel", ""),
    *[("bind-key", "-T", table, "User0", "send-keys", "-X", "copy-pipe-and-cancel")
      for table in ("copy-mode", "copy-mode-vi")],
    *[("bind-key", "-T", table, "User1", "send-keys", "-X", "cancel")
      for table in ("copy-mode", "copy-mode-vi")],
)


# Claude Code's fullscreen mode (alternate screen): the prompt and status
# line stay at the bottom of the pane also right after /clear (#274); inline
# it would draw them under the header, at the top.
FULLSCREEN_ENV = "CLAUDE_CODE_NO_FLICKER=1"


def start(queue: Queue, command: list[str]) -> None:
    agent = profiles.get(queue.profile)
    fullscreen = [] if agent is not None and agent.is_command else ["env", FULLSCREEN_ENV]
    _tmux(
        "new-session", "-d", "-s", target(queue.id), "-x", "200", "-y", "50",
        "-c", queue.project_path,
        shlex.join([*profiles.env_assignments(queue.profile), *fullscreen, *command]),
    )
    make_transparent()


def make_transparent() -> None:
    """Server-wide options (idempotent; the server may have been started
    before ccc set them)."""
    tmux.load_config(_tmux)  # ccc's own tmux.conf (#335 #336), nothing of a stock tmux
    for args in TRANSPARENT_OPTIONS:
        _tmux(*args)
    unbind_detach_key()


def unbind_detach_key() -> None:
    """The key an earlier ccc bound to leave a session (Ctrl+], or the one
    set in Settings) goes (#400): on a server that outlived the upgrade it
    would still close Claude Code."""
    result = _tmux("show-options", "-gv", DETACH_OPTION)
    old = result.stdout.strip() if result.returncode == 0 else ""
    if not old:
        return
    _tmux("unbind-key", "-n", old)
    _tmux("set-option", "-gu", DETACH_OPTION)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _signal(pid: int, sig: int) -> None:
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        pass


def _wait_gone(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(min(0.2, seconds))
    return not _pid_alive(pid)


def stop(queue_id: int) -> None:
    """End the conversation's interactive process — and make sure it's
    really gone, not left running without its tmux pane."""
    pid = pane_pid(queue_id)
    _tmux("kill-session", "-t", exact(queue_id))
    if pid is None or _wait_gone(pid, STOP_GRACE_SECONDS):
        return
    _signal(pid, signal.SIGTERM)
    if not _wait_gone(pid, STOP_TERM_SECONDS):
        _signal(pid, signal.SIGKILL)


# --- shells on a board (#264) ------------------------------------------------
# A board's shell tile is a session on this server too, so it survives ccc
# restarting (the TUI is only a client of it): "sh<tile id>".

def shell_target(tile_id: int) -> str:
    return f"sh{tile_id}"


def shell_exact(tile_id: int) -> str:
    return f"={shell_target(tile_id)}:"


def shell_running(tile_id: int) -> bool:
    return _tmux("has-session", "-t", shell_exact(tile_id)).returncode == 0


def ensure_shell(tile_id: int, folder: str) -> bool:
    """The tile's shell (the user's $SHELL in `folder`, ~ if it's gone);
    started when it isn't running. True when it runs."""
    if shell_running(tile_id):
        return True
    folder = os.path.expanduser(folder or "~")
    if not os.path.isdir(folder):
        folder = os.path.expanduser("~")
    _tmux("new-session", "-d", "-s", shell_target(tile_id), "-x", "200", "-y", "50", "-c", folder,
          *shell_command(tile_id))
    make_transparent()
    return shell_running(tile_id)


# Prints the tile's saved screen, a line saying when it's from, then becomes the shell.
_RESTORE_SCRIPT = 'cat -- "$1"; printf "\\033[2m— %s —\\033[0m\\n" "$2"; exec "$3"'


def shell_command(tile_id: int) -> list[str]:
    """What a shell tile's session runs: the user's shell — after its saved screen when there is one (#412,
    tile_resume: kept only when that's turned on). CCC_TILE=<tile id> in its environment tells ccc's hooks
    in Claude Code which tile they run in (tile_hooks)."""
    from datetime import datetime

    from ccc import tile_hooks, tile_resume

    tile_hooks.clear(tile_id)  # a new shell: what an agent in the old one said is over
    env = ["env", f"{tile_hooks.ENV}={tile_id}"]
    shell = os.environ.get("SHELL") or "/bin/sh"
    saved = tile_resume.history_file(tile_id)
    try:
        when = datetime.fromtimestamp(saved.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        return [*env, shell]
    return [*env, "/bin/sh", "-c", _RESTORE_SCRIPT, "ccc-restore", str(saved),
            _("restored from {time}").format(time=when), shell]


def type_in_shell(tile_id: int, line: str) -> bool:
    """Type a line into the shell tile and press Enter (it's at its prompt: tile_resume checks)."""
    try:
        typed = _tmux("send-keys", "-t", shell_exact(tile_id), "-l", line)
        if typed.returncode != 0:
            return False
        return _tmux("send-keys", "-t", shell_exact(tile_id), "Enter").returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def shell_pids() -> dict[int, int]:
    """{tile id: its shell's pid} of every running shell tile, in one tmux call. Empty when tmux fails:
    the board's poll (a TUI worker, where an exception ends ccc) calls it."""
    pids: dict[int, int] = {}
    try:
        result = _tmux("list-panes", "-a", "-F", "#{session_name} #{pane_pid}")
    except (OSError, subprocess.SubprocessError):
        return pids
    if result.returncode != 0:
        return pids
    for line in result.stdout.splitlines():
        name, _sep, pid = line.partition(" ")
        if name.startswith("sh") and name[2:].isdigit() and pid.strip().isdigit():
            pids.setdefault(int(name[2:]), int(pid))
    return pids


def capture_shell(tile_id: int, history: int = 0) -> str:
    """The shell tile's screen — with `history` lines above it, wrapped lines joined; "" when tmux fails
    (see shell_pids)."""
    more = ("-J", "-S", f"-{history}") if history > 0 else ()
    try:
        result = _tmux("capture-pane", "-p", *more, "-t", shell_exact(tile_id))
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def line_position(target: str) -> int | None:
    """The line the cursor is on, counted from the top of the pane's whole history (#411: `ccc tile run`
    gives it, `ccc tile wait-output --after-line` reads only from there); None when tmux can't say."""
    result = _tmux("display-message", "-p", "-t", target, "#{history_size} #{cursor_y}")
    try:
        history_size, cursor = (int(n) for n in result.stdout.split())
    except ValueError:
        return None
    return history_size + cursor


def capture_text(target: str, last: int = 0, since: int | None = None) -> str:
    """The pane's text, wrapped lines joined, no colours: from line `since` (as line_position counts) when
    given, else the screen with `last` lines of history above it. "" when tmux fails."""
    if since is not None:
        size = _tmux("display-message", "-p", "-t", target, "#{history_size}").stdout.strip()
        if not size.isdigit():
            return ""
        start = since - int(size)
        more = ("-S", str(start) if start > -int(size) else "-")
    else:
        more = ("-S", f"-{last}") if last > 0 else ()
    try:
        result = _tmux("capture-pane", "-p", "-J", *more, "-t", target)
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def end_shell(tile_id: int) -> None:
    """The tile is gone: its shell ends too, its saved screen goes."""
    from ccc import tile_hooks, tile_resume

    tile_resume.forget_history(tile_id)
    tile_hooks.clear(tile_id)
    _tmux("kill-session", "-t", shell_exact(tile_id))


END_GRACE_SECONDS = 4.0


def end(queue_id: int, sleep=time.sleep, clock=time.monotonic) -> None:
    """Close the conversation's Claude Code the way the user would: `/exit`
    typed into it. One that doesn't leave in END_GRACE_SECONDS (busy, hung)
    is stopped."""
    if not is_running(queue_id):
        return
    paste_and_submit(queue_id, "/exit")
    deadline = clock() + END_GRACE_SECONDS
    while clock() < deadline:
        if not is_running(queue_id):
            return
        sleep(0.2)
    stop(queue_id)


# Only Claude Code's own notice counts: a tool-result line ("⎿") that starts with it. Text a tool
# printed (a file, command output) is indented under another marker or sits mid-line, so it can't fake a limit.
_LIMIT_RE = re.compile(r"^⎿\s+You['’]ve hit your [\w\- ]{1,30}?limit\b")


# Claude Code's input box: its prompt line between two rules (newer: "────"; older: a "╭──╮ │ > │ ╰──╯" box), with only
# its status lines (mode, hints) under the lower rule.
_RULE_RE = re.compile(r"^[╭╰]?[─━]{10,}[╮╯]?$")
_CHOICE_RE = re.compile(r"^❯\s*\d+\.\s")
_STATUS_LINES = 6  # a status line of your own can be a few lines high


def prompt_on_screen(pane: str) -> bool:
    """True when Claude Code's input box is the latest thing on its screen — typing goes into it (also while Claude
    works, where Enter queues the message). False with a dialog in its place (an approval, a question, the folder
    trust, anything new) and when unsure: what is pasted with Enter must never pick a dialog's choice
    (Icenux/ccc_android#138)."""
    lines = [ln.strip() for ln in pane.splitlines() if ln.strip()]
    rules = [i for i, line in enumerate(lines) if _RULE_RE.match(line)]
    if len(rules) < 2 or len(lines) - 1 - rules[-1] > _STATUS_LINES:
        return False
    box = [line.strip("│").strip() for line in lines[rules[-2] + 1:rules[-1]]]
    return bool(box) and box[0].startswith(("❯", ">")) and not _CHOICE_RE.match(box[0])


def takes_typed_input(pane: str) -> bool:
    """The screen of a working Claude Code takes a typed message: its input box, no usage limit."""
    return prompt_on_screen(pane) and limit_message(pane) is None


def paste_into_prompt(queue_id: int, text: str) -> DeliveryResult | None:
    """Paste and submit `text` if Claude Code's input box is on its screen right now (looked at just before the
    paste, takes_typed_input); None, nothing pasted, when it isn't."""
    if not takes_typed_input(capture(queue_id)):
        return None
    return paste_and_submit(queue_id, text)


def limit_message(pane: str) -> str | None:
    """The "You've hit your 5-hour limit · resets 8pm" notice when it is the
    latest thing on the screen (nothing was answered or typed after it), else
    None. Claude Code does not report a blocked state for this, so the screen
    is all there is to see."""
    lines = [ln.strip() for ln in pane.splitlines() if ln.strip()]
    for i in range(len(lines) - 1, -1, -1):
        if _LIMIT_RE.match(lines[i]):
            after = lines[i + 1:]
            if any(ln.startswith(("●", "❯ ")) and len(ln) > 2 and ln != "❯" for ln in after):
                return None  # answered or a new message typed: no longer stuck
            return " ".join(lines[i:i + 3])
        # keep scanning only through the last screenful
        if len(lines) - i > 25:
            break
    return None


def capture(queue_id: int) -> str:
    result = _tmux("capture-pane", "-p", "-t", exact(queue_id))
    return result.stdout if result.returncode == 0 else ""


# Keys the phone's terminal may press (tmux key names): Claude Code's
# menus, history, interrupt and completion — nothing else.
KEYS = frozenset({"Enter", "Escape", "Tab", "BTab", "Up", "Down", "Left", "Right", "Home", "End", "PageUp",
                  "PageDown", "BSpace", "Space", "C-c", "C-d", "C-l", "C-o", "C-r", "C-t", "C-u"})
TYPE_MAX_CHARS = 200


@dataclass(frozen=True)
class Screen:
    text: str  # with its colours (ANSI escapes)
    width: int
    height: int
    cursor_x: int
    cursor_y: int


def screen(queue_id: int) -> Screen | None:
    """What the conversation's Claude Code shows now, colours included
    (None: it isn't running)."""
    shown = _tmux("capture-pane", "-p", "-e", "-t", exact(queue_id))
    size = _tmux("display-message", "-p", "-t", exact(queue_id),
                 "#{pane_width} #{pane_height} #{cursor_x} #{cursor_y}")
    if shown.returncode != 0 or size.returncode != 0:
        return None
    try:
        width, height, x, y = (int(n) for n in size.stdout.split())
    except ValueError:
        return None
    return Screen(shown.stdout, width, height, x, y)


HISTORY_MAX_LINES = 5000


def history(queue_id: int, lines: int) -> str:
    """The last LINES lines that scrolled off the top of the conversation's screen (colours included).
    Empty when Claude Code runs on the alternate screen (fullscreen): it keeps its scrollback itself."""
    lines = max(0, min(lines, HISTORY_MAX_LINES))
    if not lines:
        return ""
    result = _tmux("capture-pane", "-p", "-e", "-t", exact(queue_id), "-S", f"-{lines}", "-E", "-1")
    return result.stdout if result.returncode == 0 else ""


def press(queue_id: int, keys: list[str]) -> DeliveryResult:
    """Press KEYS (tmux names) in the conversation's Claude Code."""
    unknown = [k for k in keys if k not in KEYS]
    if unknown or not keys:
        return DeliveryResult(delivered=False, error=f"not an allowed key: {', '.join(unknown) or '(none)'}")
    result = _tmux("send-keys", "-t", exact(queue_id), *keys)
    if result.returncode != 0:
        return DeliveryResult(delivered=False, error=result.stderr.strip() or "tmux send-keys failed")
    return DeliveryResult(delivered=True)


def type_text(queue_id: int, text: str) -> DeliveryResult:
    """Type a few characters as they are (an answer to a menu, a "y") —
    no control characters; longer text goes through paste_and_submit."""
    if not text or len(text) > TYPE_MAX_CHARS or any(ord(c) < 32 or ord(c) == 127 for c in text):
        return DeliveryResult(delivered=False, error="text to type must be short, without control characters")
    # "--": text that starts with a dash is text, not a flag of send-keys.
    result = _tmux("send-keys", "-t", exact(queue_id), "-l", "--", text)
    if result.returncode != 0:
        return DeliveryResult(delivered=False, error=result.stderr.strip() or "tmux send-keys failed")
    return DeliveryResult(delivered=True)


def pane_pid(queue_id: int) -> int | None:
    result = _tmux("display-message", "-p", "-t", exact(queue_id), "#{pane_pid}")
    try:
        return int(result.stdout.strip())
    except ValueError:
        return None


def parse_remote_url(pane_text: str) -> str | None:
    match = _REMOTE_URL_RE.search(pane_text)
    return match.group(0) if match else None


# Claude Code's folder-trust dialog: (question, the "yes" choice) for each
# wording seen so far. Newer versions ask "Quick safety check: Is this a
# project you created or one you trust?" with "No, exit" pre-selected.
TRUST_DIALOGS: tuple[tuple[str, str], ...] = (
    ("Do you trust the files in this folder?", "Yes, proceed"),
    ("Is this a project you created or one you trust?", "Yes, I trust this folder"),
)
TRUST_SELECT_ATTEMPTS = 4
TRUST_SELECT_PAUSE_SECONDS = 0.3


def _trust_dialog(pane_text: str) -> tuple[str, str] | None:
    for question, yes in TRUST_DIALOGS:
        if question in pane_text and yes in pane_text:
            return question, yes
    return None


def needs_trust_confirmation(pane_text: str) -> bool:
    """True only while interactive Claude shows its folder-trust dialog
    (headless -p skips it; the user picked the folder in ccc, so the
    daemon accepts it). Deliberately narrow: the question AND its "yes"
    choice must be on screen, so Claude merely quoting the phrase, or any
    other prompt — tool permission questions in particular — never
    matches. Callers additionally limit this to just after startup."""
    return _trust_dialog(pane_text) is not None


def trust_choice_selected(pane_text: str) -> bool | None:
    """Whether the dialog's cursor (❯) is on its "yes" choice; None when
    there's no trust dialog. Only lines from the question down count —
    the scrollback above may hold old "❯ prompt" lines."""
    dialog = _trust_dialog(pane_text)
    if dialog is None:
        return None
    question, yes = dialog
    lines = pane_text.splitlines()
    start = max(i for i, line in enumerate(lines) if question in line)
    selected = next((line for line in lines[start:] if "❯" in line), "")
    return yes in selected


def confirm(queue_id: int, sleep=time.sleep) -> bool:
    """Accept the folder-trust dialog: move the cursor to the "yes" choice
    and press Enter only once the screen shows it selected — Enter on a
    pre-selected "No, exit" would quit Claude. True if confirmed."""
    for _attempt in range(TRUST_SELECT_ATTEMPTS):
        selected = trust_choice_selected(capture(queue_id))
        if selected is None:
            return False
        if selected:
            _tmux("send-keys", "-t", exact(queue_id), "Enter")
            return True
        _tmux("send-keys", "-t", exact(queue_id), "Down")
        sleep(TRUST_SELECT_PAUSE_SECONDS)
    return False


# Claude Code's "send now" (keybinding action chat:sendNow, Claude Code 2.1.275+): the message goes
# out at once — work that can go to the background does, else the turn is interrupted — where Enter
# while Claude works only queues it until the turn ends. Ctrl+X Ctrl+S is the binding Claude Code
# documents as working in every terminal (Ctrl+Enter reaches it as plain Enter in many, tmux too).
# code.claude.com/docs/en/keybindings, …/interactive-mode
SEND_NOW_KEYS = ("C-x", "C-s")


def paste_and_submit(queue_id: int, text: str, submit: bool = True, now: bool = False) -> DeliveryResult:
    """Paste the prompt as ONE bracketed paste (plain send-keys would turn
    each newline into Enter and submit a multi-line prompt line by line),
    then press Enter to send it — or, with submit=False, leave it in
    Claude's input line. now=True sends it with Claude Code's own "send
    now" (SEND_NOW_KEYS) instead of Enter: Claude looks at it right away
    rather than after the turn."""
    buffer = f"ccc-{queue_id}"
    steps = [
        (("load-buffer", "-b", buffer, "-"), text),
        (("paste-buffer", "-p", "-d", "-b", buffer, "-t", exact(queue_id)), None),
    ]
    if submit and now:
        steps.append((("send-keys", "-t", exact(queue_id), *SEND_NOW_KEYS), None))
    elif submit:
        steps.append((("send-keys", "-t", exact(queue_id), "Enter"), None))
    for args, input_text in steps:
        result = _tmux(*args, input_text=input_text)
        if result.returncode != 0:
            return DeliveryResult(delivered=False, error=result.stderr.strip() or f"tmux {args[0]} failed")
    return DeliveryResult(delivered=True)
