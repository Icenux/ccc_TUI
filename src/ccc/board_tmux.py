"""Boards in tmux (#264): each open board is a window on ccc's own tmux
server ("ccc"), each tile a pane in it — a nested tmux client attached to
the conversation's session (attach_cli, as the Claude Code pane beside
Conversations) or to a shell session (attach_cli --shell), both on the
"ccc-sessions" server. Nothing is emulated, every Claude Code feature works.

A board's window: its tabs (tui.board_tabs, all open boards), its tiles and
the prompt bar (tui.cli_bar) under them. While a board is shown, ccc's own
pane (the TUI) and its key strip are moved into that window
(join-pane) — on the left and at the bottom; leaving the board moves them
back into a window of their own. Boards in the background keep running:
their windows stay, only not shown.

Everything here is callable from any process on ccc's server — the TUI, the
tab row, the keys (board_cli through run-shell): it finds ccc's pane by the
server option MAIN_OPTION, which the TUI sets when it starts."""
from __future__ import annotations

import fcntl
import functools
import os
import shlex
import subprocess
import sys
import threading

from ccc import board_layout, keymap, tmux
from ccc.i18n import _
from ccc.models import Board, BoardTile

# Server option: ccc's own pane (the TUI), wherever it is now.
MAIN_OPTION = "@ccc-main-pane"
# Window option: the board the window shows.
BOARD_OPTION = "@ccc-board"
# Pane options: what a pane of a board window is.
TABS_OPTION = "@ccc-board-tabs"
BAR_OPTION = "@ccc-board-bar"
TILE_OPTION = "@ccc-tile"  # the tile id
TILE_QUEUE_OPTION = "@ccc-tile-queue"  # its conversation ("" for a shell)
TILE_NUMBER_OPTION = "@ccc-tile-number"  # 1…9 on the board
TILE_RESUME_OPTION = "@ccc-tile-resume"  # "1": a shell tile offers what ran before a restart (#412)
# The same options as the Claude Code pane's (tui.cli_pane).
TITLE_OPTION = "@ccc-title"
STRIP_OPTION = "@ccc-strip"
FOOTER_OPTION = "@ccc-footer"
# Window option: the layout mode is on (Alt+B; the key strip shows its keys).
LAYOUT_MODE_OPTION = "@ccc-layout-mode"
LAYOUT_TABLE = "ccc-layout"
# Server option: the keys bound in the root table for the shown board (as
# cli_pane.BOUND_OPTION; the two are never bound at once).
BOUND_OPTION = "@ccc-bound-keys"

# theme.TMUX_FRAME / TMUX_ACCENT (a test keeps them the same): not imported —
# the keys run this module in a process of their own (board_cli), and the
# theme loads Textual, half a second before Alt+0 could move the keyboard.
BORDER_COLOR = "colour29"
ACCENT = "colour121"
LAYOUT_COLOR = "yellow"


# ccc runs these in worker threads, the tab row and the keys (board_cli) in
# processes of their own; two at once would make a board's window twice
# (both see none yet) or lay it out over each other: one at a time — a
# thread lock, and a file lock for the other processes.
_LOCK = threading.RLock()
_DEPTH = threading.local()


def _lock_path() -> str:
    return os.path.join(tmux.socket_dir(), "board.lock")


def _serial(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        with _LOCK:
            depth = getattr(_DEPTH, "n", 0)
            handle = None
            if depth == 0:
                try:
                    handle = open(_lock_path(), "a")
                    fcntl.flock(handle, fcntl.LOCK_EX)
                except OSError:
                    handle = None  # no lock file: still one at a time in this process
            _DEPTH.n = depth + 1
            try:
                return function(*args, **kwargs)
            finally:
                _DEPTH.n = depth
                if handle is not None:
                    handle.close()  # also releases the lock
    return wrapper


def _tmux(*args: str) -> subprocess.CompletedProcess:
    command = tmux.own(*args)
    try:
        return subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=5)
    except (OSError, subprocess.TimeoutExpired) as error:
        # A tmux that hangs or is gone is a failed command, like any other:
        # callers run in the TUI's worker threads, where an exception ends ccc.
        return subprocess.CompletedProcess(command, 1, "", f"{type(error).__name__}: {error}")


def _tmux_all(commands: list[tuple[str, ...]]) -> None:
    """Several tmux commands in one call (`a ; b ; c`): binding the keys
    is ~40 commands, each its own process otherwise."""
    if not commands:
        return
    args: list[str] = []
    for command in commands:
        if args:
            args.append(";")
        args.extend(command)
    _tmux(*args)


def _out(*args: str) -> str:
    result = _tmux(*args)
    return result.stdout.strip() if result.returncode == 0 else ""


def available() -> bool:
    """Boards need ccc running in its tmux (the ccc-tui service): then its
    window can be split into tiles."""
    from ccc.tui import cli_pane

    return cli_pane.available() and cli_pane.on_ccc_server()


# --- what's where -------------------------------------------------------------

def set_main_pane(pane: str) -> None:
    _tmux("set-option", "-s", MAIN_OPTION, pane)


def main_pane() -> str | None:
    pane = _out("show-options", "-sv", MAIN_OPTION)
    if not pane:
        return None
    return pane if _out("display-message", "-p", "-t", pane, "#{pane_id}") == pane else None


def board_windows() -> dict[int, str]:
    """{board id: window id} of every open board."""
    windows: dict[int, str] = {}
    for line in _out("list-windows", "-a", "-F", f"#{{window_id}} #{{{BOARD_OPTION}}}").splitlines():
        window, _sep, board = line.partition(" ")
        if board.strip().isdigit():
            windows.setdefault(int(board), window)
    return windows


def window_of(pane: str) -> str:
    return _out("display-message", "-p", "-t", pane, "#{window_id}")


def shown_board(main: str | None = None) -> int | None:
    """The board whose window ccc's pane is in now."""
    main = main or main_pane()
    if main is None:
        return None
    value = _out("display-message", "-p", "-t", main, f"#{{{BOARD_OPTION}}}")
    return int(value) if value.isdigit() else None


def _panes(window: str) -> list[dict[str, str]]:
    fields = ("pane_id", TILE_OPTION, TABS_OPTION, BAR_OPTION, STRIP_OPTION, TILE_NUMBER_OPTION, "pane_active",
              "pane_width", "pane_height")
    lines = _out("list-panes", "-t", window, "-F", "\t".join(f"#{{{f}}}" for f in fields)).splitlines()
    return [dict(zip(fields, line.split("\t"))) for line in lines]


def tile_panes(window: str) -> dict[int, str]:
    """{tile id: pane id} in a board's window."""
    return {int(p[TILE_OPTION]): p["pane_id"] for p in _panes(window) if p[TILE_OPTION].isdigit()}


def active_tile(window: str) -> int | None:
    for pane in _panes(window):
        if pane["pane_active"] == "1" and pane[TILE_OPTION].isdigit():
            return int(pane[TILE_OPTION])
    return None


def _flagged(window: str, option: str) -> str | None:
    return next((p["pane_id"] for p in _panes(window) if p[option]), None)


def window_size(window: str) -> tuple[int, int]:
    width, _sep, height = _out("display-message", "-p", "-t", window, "#{window_width} #{window_height}").partition(" ")
    try:
        return int(width), int(height)
    except ValueError:
        return 0, 0


# --- commands of the panes -----------------------------------------------------

def _loop(command: list[str]) -> str:
    """A tile's program, again a second after it ends: a shell's `exit` or
    Claude ending only reconnect the tile — a tile goes when it's removed."""
    return f"while :; do {shlex.join(command)}; sleep 1; done"


def tile_command(tile: BoardTile) -> str:
    if tile.queue_id is not None:
        return _loop([sys.executable, "-m", "ccc.attach_cli", str(tile.queue_id)])
    return _loop([sys.executable, "-m", "ccc.attach_cli", "--shell", str(tile.id), tile.folder or "~"])


def tabs_command(db_path: str) -> str:
    return shlex.join([sys.executable, "-m", "ccc.tui.board_tabs", str(db_path)])


def bar_command(db_path: str) -> str:
    return shlex.join([sys.executable, "-m", "ccc.tui.cli_bar", str(db_path)])


def board_cli(db_path: str, *args: str) -> str:
    return shlex.join([sys.executable, "-m", "ccc.board_cli", "--db", str(db_path), *args])


# Server option holding the start of every board_cli command line (the
# interpreter and the database, quoted for the shell). Keys and hooks name
# it as a format, which run-shell expands only when it runs: the paths are
# never part of a tmux command line, so nothing in them (quotes, "$",
# backslashes) has to survive tmux's own parsing — a nested command is
# parsed more than once, and tmux versions disagree on "$" there.
CLI_OPTION = "@ccc-board-cli"


def _cli_option(db_path: str) -> tuple[str, ...]:
    return ("set-option", "-s", CLI_OPTION, board_cli(db_path))


def _run(*args: str) -> str:
    """The tmux command running `board_cli ARGS` in the background; ARGS
    may hold formats (#{pane_id}), expanded like the option."""
    return "run-shell -b " + shlex.quote(" ".join([f"#{{{CLI_OPTION}}}", *map(shlex.quote, args)]))


# --- the window ------------------------------------------------------------------

def border_format() -> str:
    """A tile's title row: "⌨ typing here" on the active one, its title
    (number, state, name, folder — ccc keeps it current, see set_titles);
    the layout mode's note while it's on."""
    typing = (f"#[fg=black#,bg={ACCENT}#,bold] {_('⌨ typing here')} #[default]")
    mode = f"#[fg=black#,bg={LAYOUT_COLOR}#,bold] {_('LAYOUT MODE')} #[default] "
    return (f"#{{?#{{&&:#{{pane_active}},#{{{TILE_OPTION}}}}},"
            f"#{{?#{{{LAYOUT_MODE_OPTION}}},{mode},{typing}}},}}"
            f"#{{?#{{{TITLE_OPTION}}}, #{{{TITLE_OPTION}}} ,}}")


def _style_window(window: str) -> None:
    for name, value in (
        ("pane-border-status", "top"),
        ("pane-border-format", border_format()),
        ("pane-border-style", f"fg={BORDER_COLOR}"),
        ("pane-active-border-style", f"fg={ACCENT},bold"),
    ):
        _tmux("set-option", "-w", "-t", window, name, value)


def _mark_tile(pane: str, tile: BoardTile) -> None:
    _tmux("set-option", "-p", "-t", pane, TILE_OPTION, str(tile.id))
    _tmux("set-option", "-p", "-t", pane, TILE_QUEUE_OPTION, str(tile.queue_id or ""))
    _tmux("set-option", "-p", "-t", pane, TILE_NUMBER_OPTION, str(tile.position))


def _zoomed(target: str) -> bool:
    """A pane has the whole window (of `target`, a window or one of its panes)."""
    return _out("display-message", "-p", "-t", target, "#{window_zoomed_flag}") == "1"


def _session_of(pane: str) -> str:
    return _out("display-message", "-p", "-t", pane, "#{session_id}")


@_serial
def open_window(storage, board: Board, keys: dict[str, str] | None = None) -> str | None:
    """The board's window (created with its tabs, tiles and bar when it isn't
    open). None when tmux refused — or ccc's pane isn't known."""
    window = board_windows().get(board.id)
    if window is not None:
        return window
    main = main_pane()
    if main is None:
        return None
    result = _tmux("new-window", "-d", "-t", f"{_session_of(main)}:", "-n", board.name or "board",
                   "-P", "-F", "#{window_id} #{pane_id}", tabs_command(storage.db_path))
    if result.returncode != 0:
        return None
    window, _sep, tabs = result.stdout.strip().partition(" ")
    _tmux("set-option", "-w", "-t", window, BOARD_OPTION, str(board.id))
    _tmux("set-option", "-w", "-t", window, "automatic-rename", "off")
    _tmux("set-option", "-p", "-t", tabs, TABS_OPTION, str(board.id))
    _style_window(window)
    bar = _tmux("split-window", "-v", "-d", "-l", "1", "-t", tabs, "-P", "-F", "#{pane_id}",
                bar_command(storage.db_path)).stdout.strip()
    if bar:
        _tmux("set-option", "-p", "-t", bar, BAR_OPTION, str(board.id))
    storage.update_board(board.id, is_open=True)
    sync(storage, board.id, keys)
    return window


@_serial
def sync(storage, board_id: int, keys: dict[str, str] | None = None) -> None:
    """The open window matches the board's tiles: removed ones closed, new
    ones started, numbers updated; laid out again."""
    window = board_windows().get(board_id)
    board = storage.find_board(board_id)
    if window is None or board is None:
        return
    tiles = storage.board_tiles(board_id)
    wanted = {t.id: t for t in tiles}
    have = tile_panes(window)
    for tile_id, pane in have.items():
        if tile_id not in wanted:
            _tmux("kill-pane", "-t", pane)
    for tile in tiles:
        pane = have.get(tile.id)
        if pane is None:
            # Split the biggest pane of the board (the tabs may be one row: no room there); laid out below.
            spare = [p for p in _panes(window) if p[TILE_OPTION] or p[TABS_OPTION]]
            anchor = max(spare, key=lambda p: int(p["pane_width"] or 0) * int(p["pane_height"] or 0))["pane_id"] \
                if spare else window
            pane = _tmux("split-window", "-d", "-t", anchor, "-P", "-F", "#{pane_id}",
                         tile_command(tile)).stdout.strip()
            if not pane:
                continue
        _mark_tile(pane, tile)
    _tmux("rename-window", "-t", window, board.name or "board")
    relayout(storage, board_id)


def shape_for(board: Board, tiles: list[BoardTile]) -> dict | None:
    """The stored shape when it has exactly these tiles, else the preset's."""
    ids = [t.id for t in tiles]
    shape = board_layout.load_shape(board.shape)
    if shape is not None and sorted(board_layout.shape_tiles(shape)) == sorted(ids):
        return shape
    return board_layout.preset_shape(board.preset, ids)


def _number(pane: str) -> int:
    return int(pane.lstrip("%"))


@_serial
def relayout(storage, board_id: int) -> bool:
    """Put the board's panes where they belong (board_layout.window)."""
    window = board_windows().get(board_id)
    board = storage.find_board(board_id)
    if window is None or board is None:
        return False
    panes = _panes(window)
    tabs = next((p["pane_id"] for p in panes if p[TABS_OPTION]), None)
    bar = next((p["pane_id"] for p in panes if p[BAR_OPTION]), None)
    if tabs is None or bar is None:
        return False
    main = main_pane()
    ccc = main if main is not None and window_of(main) == window else None
    strip = next((p["pane_id"] for p in panes if p[STRIP_OPTION]), None) if ccc is not None else None
    strip_rows = next((int(p["pane_height"]) for p in panes if p[STRIP_OPTION]), 1) if ccc is not None else 1
    tiles = storage.board_tiles(board_id)
    have = tile_panes(window)
    tiles = [t for t in tiles if t.id in have]
    shape = shape_for(board, tiles)
    width, height = window_size(window)
    if not width:
        return False
    if _zoomed(window):
        return False  # a tile (or ccc for a dialog) has the whole window: later
    cell = board_layout.window(width, height, shape, {t.id: _number(have[t.id]) for t in tiles},
                               _number(tabs), _number(bar),
                               ccc=_number(ccc) if ccc else None, strip=_number(strip) if strip else None,
                               strip_rows=strip_rows)
    _order_panes(window, [f"%{p}" for p in cell.panes()])
    return _tmux("select-layout", "-t", window, board_layout.dump(cell)).returncode == 0


def _order_panes(window: str, wanted: list[str]) -> None:
    """The window's panes in `wanted` order. select-layout puts the panes
    into a layout's places in the window's own pane order — not by the pane
    ids written in it."""
    current = _out("list-panes", "-t", window, "-F", "#{pane_id}").split()
    if sorted(current) != sorted(wanted):
        return
    for index, pane in enumerate(wanted):
        if current[index] != pane:
            other = current.index(pane)
            _tmux("swap-pane", "-d", "-s", pane, "-t", current[index])
            current[index], current[other] = current[other], current[index]


def out_of_place(window: str) -> bool:
    """The tabs, the bar or ccc's menu aren't their size: something else
    resized them (the key strip growing and shrinking gives its rows to the
    pane above it) — lay the board out again. A tile's size is the user's."""
    panes = _panes(window)
    main = main_pane()
    for pane in panes:
        if pane[TABS_OPTION] and len(panes) > 2 and pane["pane_height"] != str(board_layout.TABS_ROWS - 1):
            return True
        if pane[BAR_OPTION] and pane["pane_height"] != str(board_layout.BAR_ROWS):
            return True
        if pane["pane_id"] == main and pane["pane_width"] != str(board_layout.SIDEBAR_COLUMNS):
            return True
    return False


@_serial
def tidy(storage, board_id: int) -> None:
    """The shown board as it should be: laid out again when out of place,
    else what the user did to the tiles kept (capture)."""
    window = board_windows().get(board_id)
    if window is None or layout_mode(window):
        return
    if _zoomed(window):
        return
    if set(tile_panes(window)) != {t.id for t in storage.board_tiles(board_id)}:
        sync(storage, board_id)  # a conversation archived / deleted elsewhere, a tile added
    elif out_of_place(window):
        relayout(storage, board_id)
    else:
        capture(storage, board_id)


@_serial
def capture(storage, board_id: int) -> bool:
    """Keep what the user did to the tiles in tmux (resized, moved in layout
    mode): their shape and numbers. True when something changed."""
    window = board_windows().get(board_id)
    board = storage.find_board(board_id)
    if window is None or board is None:
        return False
    have = tile_panes(window)
    if not have:
        return False
    try:
        root = board_layout.parse(_out("display-message", "-p", "-t", window, "#{window_layout}"))
    except ValueError:
        return False
    if _zoomed(window):
        return False
    tile_of = {_number(pane): tile for tile, pane in have.items()}
    cells = board_layout.tile_cells(root, set(tile_of))
    if cells is None:
        return False
    shape = board_layout.shape_of(cells, tile_of)
    order = board_layout.shape_tiles(shape)
    changed = False
    tiles = storage.board_tiles(board_id)
    if [t.id for t in tiles if t.id in have] != order:
        storage.order_board_tiles(board_id, order)
        for number, tile_id in enumerate(order, start=1):
            _tmux("set-option", "-p", "-t", have[tile_id], TILE_NUMBER_OPTION, str(number))
        changed = True
    preset = board_layout.preset_shape(board.preset, order)
    stored = board_layout.dump_shape(None if _same_shape(shape, preset) else shape)
    if stored != board.shape and not (stored is None and board.shape is None):
        if board.shape is None and _same_shape(shape, preset):
            return changed
        storage.update_board(board_id, shape=stored)
        changed = True
    return changed


def _same_shape(a: dict | None, b: dict | None, tolerance: float = 0.03) -> bool:
    """The same arrangement with (nearly) the same proportions."""
    if a is None or b is None:
        return a is b
    if ("tile" in a) != ("tile" in b):
        return False
    if "tile" in a:
        return a["tile"] == b["tile"]
    if a["t"] != b["t"] or len(a["c"]) != len(b["c"]):
        return False
    wa = [float(c.get("s", 1.0)) for c in a["c"]]
    wb = [float(c.get("s", 1.0)) for c in b["c"]]
    sa, sb = sum(wa) or 1.0, sum(wb) or 1.0
    if any(abs(x / sa - y / sb) > tolerance for x, y in zip(wa, wb)):
        return False
    return all(_same_shape(x, y, tolerance) for x, y in zip(a["c"], b["c"]))


def set_titles(storage, board_id: int, titles: dict[int, str], offers: set[int] | frozenset[int] = frozenset()) -> None:
    """The tiles' title rows (ccc refreshes them: state, name, folder) — tmux text with styles (the
    marker's colour); the caller doubles the '#' of the user's text (tui.board.tile_title). `offers`: the
    shell tiles offering what ran before a restart (#412) — their resume / dismiss keys act there."""
    window = board_windows().get(board_id)
    if window is None:
        return
    for tile_id, pane in tile_panes(window).items():
        if tile_id in titles:
            _tmux("set-option", "-p", "-t", pane, TITLE_OPTION, titles[tile_id])
        _tmux("set-option", "-p", "-t", pane, TILE_RESUME_OPTION, "1" if tile_id in offers else "")


# --- showing a board ------------------------------------------------------------

@_serial
def show(storage, board_id: int, db_path: str | None = None, keys: dict[str, str] | None = None) -> bool:
    """Show the board: its window (opened if needed) with ccc's pane and key
    strip moved into it; its keys bound. The keyboard stays where it was."""
    from ccc.tui import cli_pane

    main = main_pane()
    board = storage.find_board(board_id)
    if main is None or board is None:
        return False
    existed = board.id in board_windows()
    window = open_window(storage, board, keys)
    if window is None:
        return False
    if existed:
        sync(storage, board_id, keys)  # what changed on it meanwhile (Edit board, an archived conversation)
    here = window_of(main)
    # Where the keyboard is: in ccc it stays there; in a tile (Ctrl+PgDn) it goes on into this board's.
    in_ccc = _out("display-message", "-p", "-t", main, "#{pane_active}") == "1"
    if here != window:
        if shown_board(main) is None:
            cli_pane.close()  # the Claude Code pane beside Conversations (only a client: Claude goes on)
        strip = _flagged(here, STRIP_OPTION)
        target = _flagged(window, TABS_OPTION) or window
        if _tmux("join-pane", "-d", "-h", "-b", "-f", "-l", str(board_layout.SIDEBAR_COLUMNS),
                 "-s", main, "-t", target).returncode != 0:
            return False
        if strip is not None:
            _tmux("join-pane", "-d", "-v", "-f", "-l", "1", "-s", strip, "-t", target)
        old_board = _board_of_window(here)
        if old_board is not None:
            relayout(storage, old_board)
    relayout(storage, board_id)
    _tmux("select-window", "-t", window)
    if in_ccc or not focus_tile(board_id):
        _tmux("select-pane", "-t", main)
    _tmux(*_cli_option(db_path or storage.db_path))
    _tmux("set-hook", "-w", "-t", window, "window-resized", _run("relayout", str(board_id)))
    bind_keys(main, db_path or storage.db_path, keys)
    return True


def _board_of_window(window: str) -> int | None:
    value = _out("show-options", "-wqv", "-t", window, BOARD_OPTION)
    return int(value) if value.isdigit() else None


@_serial
def hide(storage=None) -> bool:
    """ccc's pane (and its strip) back into a window of their own; the
    board goes on in the background. False when no board was shown."""
    from ccc.tui import cli_pane

    main = main_pane()
    if main is None:
        return False
    here = window_of(main)
    board_id = _board_of_window(here)
    if board_id is None:
        return False
    set_layout_mode(False, here)
    unbind_keys()
    strip = _flagged(here, STRIP_OPTION)
    result = _tmux("break-pane", "-s", main, "-n", "ccc", "-P", "-F", "#{window_id}")
    if result.returncode != 0:
        return False
    home = result.stdout.strip()
    if strip is not None:
        _tmux("join-pane", "-d", "-v", "-f", "-l", "1", "-s", strip, "-t", main)
        _tmux("set-hook", "-w", "-t", home, "window-resized", cli_pane.fit_command(main, None, strip, sidebar=False))
    _tmux("select-window", "-t", home)
    _tmux("select-pane", "-t", main)
    if storage is not None:
        relayout(storage, board_id)
    return True


@_serial
def close(storage, board_id: int) -> None:
    """Close the board's tab: its window goes (the tiles are only clients:
    the conversations and shells go on); the board stays in the list."""
    if shown_board() == board_id:
        hide(storage)
    window = board_windows().get(board_id)
    if window is not None:
        _tmux("kill-window", "-t", window)
    storage.update_board(board_id, is_open=False)


def open_boards(storage) -> list[Board]:
    """The open boards (tabs), in the boards' order."""
    windows = board_windows()
    return [b for b in storage.list_boards() if b.id in windows]


def neighbour(storage, step: int) -> int | None:
    """The open board `step` tabs from the shown one (round)."""
    boards = open_boards(storage)
    if not boards:
        return None
    current = shown_board()
    ids = [b.id for b in boards]
    if current not in ids:
        return ids[0]
    return ids[(ids.index(current) + step) % len(ids)]


@_serial
def reopen(storage, keys: dict[str, str] | None = None) -> None:
    """Boards open before tmux itself restarted (a reboot): their tabs again."""
    windows = board_windows()
    for board in storage.list_boards():
        if board.is_open and board.id not in windows:
            open_window(storage, board, keys)


@_serial
def remove_tile(storage, tile_id: int) -> None:
    """Take the tile off its board (Del): the conversation is back in
    Conversations, a shell ends."""
    from ccc import managed_sessions

    tile = storage.remove_board_tile(tile_id)
    if tile is None:
        return
    board = storage.find_board(tile.board_id)
    if board is not None and board.shape:
        storage.update_board(board.id, shape=board_layout.dump_shape(
            board_layout.remove_tile(board_layout.load_shape(board.shape), tile_id)))
    if tile.is_shell:
        managed_sessions.end_shell(tile.id)
    sync(storage, tile.board_id)


def focus_tile(board_id: int, number: int | None = None, tile_id: int | None = None) -> bool:
    """The keyboard into a tile: by its number on the board, or its id; with
    neither the one used last (else the first)."""
    window = board_windows().get(board_id)
    if window is None:
        return False
    panes = [p for p in _panes(window) if p[TILE_OPTION].isdigit()]
    if not panes:
        return False
    if tile_id is not None:
        pane = next((p["pane_id"] for p in panes if p[TILE_OPTION] == str(tile_id)), None)
    elif number is not None:
        pane = next((p["pane_id"] for p in panes if p[TILE_NUMBER_OPTION] == str(number)), None)
    else:
        last = _out("display-message", "-p", "-t", f"{window}.{{last}}", f"#{{pane_id}} #{{{TILE_OPTION}}}").split()
        pane = last[0] if len(last) == 2 else min(panes, key=lambda p: int(p[TILE_NUMBER_OPTION] or 99))["pane_id"]
    if pane is None:
        return False
    return _tmux("select-pane", "-t", pane).returncode == 0


def zoom_main(on: bool) -> bool:
    """ccc's pane gets the whole board window (a dialog needs more than the
    menu's columns) / back. True when it changed."""
    main = main_pane()
    if main is None or shown_board(main) is None:
        return False
    zoomed = _zoomed(main)
    if zoomed == on:
        return False
    return _tmux("resize-pane", "-Z", "-t", main).returncode == 0


# --- keys -------------------------------------------------------------------------

def key_bindings(main: str, keys: dict[str, str] | None = None) -> list[tuple[str, ...]]:
    """tmux commands binding ccc's keys while a board is shown (defaults in
    brackets) — the same keys as beside the Claude Code pane:
    - ccc ↔ board (Alt+0): from ccc into the tile used last, from a tile to ccc,
    - presets (Alt+1 … Alt+9) into the active tile's Claude Code,
    - Settings (Ctrl+P), screenshot (Alt+S), next waiting (Alt+N) → ccc,
    - layout mode (Alt+B), previous / next board (Ctrl+PgUp / Ctrl+PgDn),
    - in a shell tile offering what ran before a restart: resume (Alt+R) / dismiss (Alt+D) it (#412)."""
    keys = keys or keymap.defaults()

    def key(action_id: str) -> str:
        return keymap.tmux_key(keys[action_id])

    in_ccc = f"#{{==:#{{pane_id}},{main}}}"
    run = _run
    switch = key("conversations.focus_claude")
    # From ccc back into the tile you came from: tmux's last pane, at once; only when that isn't a tile
    # (the board just opened) board_cli picks one.
    last_is_tile = f"#{{P:#{{?#{{&&:#{{pane_last}},#{{{TILE_OPTION}}}}},1,}}}}"
    into_board = f"if-shell -F '{last_is_tile}' 'last-pane' \"{run('focus')}\""
    bindings = [("bind-key", "-n", switch, "if-shell", "-F", in_ccc, into_board, f"select-pane -t {main}")]
    for number in range(1, 10):
        preset_key = key(f"conversations.preset{number}")
        bindings.append(("bind-key", "-n", preset_key, "if-shell", "-F", in_ccc, f"send-keys {preset_key}",
                         run("preset", str(number), "--pane", "#{pane_id}", "--client", "#{client_tty}")))
    for action in ("app.settings", "app.screenshot", "app.jump_waiting"):
        pressed = key(action)
        select = f"select-pane -t {main} ; " if action == "app.settings" else ""
        bindings.append(("bind-key", "-n", pressed, "if-shell", "-F", in_ccc, f"send-keys {pressed}",
                         f"{select}send-keys -t {main} {pressed}"))
    # Only in a shell tile offering what ran before a restart (#412); anywhere else the key goes on.
    for action, command in (("board.resume", "resume"), ("board.dismiss_resume", "dismiss")):
        pressed = key(action)
        bindings.append(("bind-key", "-n", pressed, "if-shell", "-F", f"#{{{TILE_RESUME_OPTION}}}",
                         run(command, "--pane", "#{pane_id}", "--client", "#{client_tty}"), f"send-keys {pressed}"))
    bindings.append(("bind-key", "-n", key("board.layout_mode"), run("layout-mode", "on")))
    bindings.append(("bind-key", "-n", key("board.next"), run("switch", "1")))
    bindings.append(("bind-key", "-n", key("board.prev"), run("switch", "-1")))
    return bindings + mouse_bindings()


DRAG_OPTION = "@ccc-drag"  # the tile an Alt+drag started in (#414)


def mouse_bindings() -> list[tuple[str, ...]]:
    """The mouse on a board (#414), bound with its keys — so only while a board is shown; elsewhere ccc's
    tmux keeps the mouse as tmux.conf has it (no border dragging, no menus):
    - drag the border between two tiles: tmux resizes them; when let go the board keeps the new sizes
      (`capture`: the weights of its shape), so the next relayout (the window resized) doesn't undo them,
    - Alt + drag from one tile onto another: the two swap places (as Ctrl+arrows in layout mode); a plain
      drag still selects text in Claude Code,
    - a click on a tile's title: the keyboard into it; the right button there: the tile's menu (tile_menu).
    The right button inside a tile stays the program's (tmux.conf)."""
    tile = f"#{{{TILE_OPTION}}}"
    run = _run
    return [
        ("bind-key", "-n", "MouseDown1Border", "if-shell", "-F", "-t", "=", tile, "select-pane -t ="),
        ("bind-key", "-n", "MouseDrag1Border", "if-shell", "-F", "-t", "=", tile, "resize-pane -M"),
        ("bind-key", "-n", "MouseDragEnd1Border", run("capture")),
        ("bind-key", "-n", "M-MouseDown1Pane", "if-shell", "-F", "-t", "=", tile,
         f"select-pane -t = ; set-option -sF {DRAG_OPTION} '#{{pane_id}}'", f"set-option -s {DRAG_OPTION} ''"),
        # Bound so that the drag isn't a text selection; it does nothing until it ends.
        ("bind-key", "-n", "M-MouseDrag1Pane", "set-option", "-s", "@ccc-dragging", "1"),
        ("bind-key", "-n", "M-MouseDragEnd1Pane", _cli("drag-swap", f"'#{{{DRAG_OPTION}}}'", "'#{mouse_pane}'")),
        ("bind-key", "-n", "MouseUp3Border", *tile_menu()),  # on release: a menu moved under the pointer stays open
    ]


def _cli(*args: str) -> str:
    """run-shell of board_cli for a menu item: double quotes, so it can sit in single ones (confirm-before);
    the args are words without spaces (actions, numbers, formats such as #{pane_id})."""
    return f'run-shell -b "#{{{CLI_OPTION}}} {" ".join(args)}"'


def tile_menu() -> tuple[str, ...]:
    """The tmux menu of a tile (right button on its title or border): split it (a new shell tile beside /
    under it, in its folder), zoom it, swap it (layout mode), run again what ran before a restart (#412),
    take it off the board, and the board's five layouts. Formats in it are the tile's (-t =); on the border
    of ccc's own column every item is greyed out."""
    from ccc.tui.board_edit import PRESET_NAMES

    def plain(text: str) -> str:  # inside #{?…,…,…}: a comma of a translation is a literal one
        return text.replace(",", "#,").replace("'", "’")

    only_tile = f"#{{?#{{{TILE_OPTION}}},,-}}"
    pane = "--pane #{pane_id}"
    close_question = plain(_("Close the tile? (y/n)"))
    entries = [
        only_tile + _("Split: a shell beside it"), "|", _cli("tile-menu", "split-h", pane),
        only_tile + _("Split: a shell under it"), "-", _cli("tile-menu", "split-v", pane),
        only_tile + _("Zoom (the whole window) / back"), "z", "resize-pane -Z -t '#{pane_id}'",
        only_tile + _("Swap it with another (layout mode)"), "s",
        "select-pane -t '#{pane_id}' ; " + _cli("layout-mode", "on"),
        f"#{{?#{{{TILE_RESUME_OPTION}}},,-}}" + _("Run again what ran before the restart"), "r",
        _cli("resume", pane, "--client", "#{client_tty}"),
        only_tile + "#{?#{" + TILE_QUEUE_OPTION + "}," + plain(_("Take the conversation off the board")) + ","
        + plain(_("Close the shell tile")) + "}", "x",
        f"confirm-before -p '{close_question}' '{_cli('tile-menu', 'close', pane)}'",
        "",
        "-" + _("Board layout"), "", "",
    ]
    for preset in board_layout.PRESETS:
        entries += [only_tile + "  " + PRESET_NAMES[preset], str(preset), _cli("tile-menu", "layout", str(preset), pane)]
    return ("display-menu", "-O", "-t", "=", "-x", "M", "-y", "M", "-T", " #{" + TITLE_OPTION + "} ", *entries)


def layout_bindings(keys: dict[str, str] | None = None) -> list[tuple[str, ...]]:
    """The layout mode's key table (Alt+B): every key stays in the mode until
    Esc or Alt+B again. 1–9 jump to a tile, arrows move the keyboard,
    Shift+arrows resize, Ctrl+arrows swap with the neighbour, z zooms."""
    keys = keys or keymap.defaults()
    stay = f"switch-client -T {LAYOUT_TABLE}"
    run = _run
    bindings: list[tuple[str, ...]] = []
    for number in range(1, 10):
        bindings.append(("bind-key", "-T", LAYOUT_TABLE, str(number), f"{run('jump', str(number))} ; {stay}"))
    for name, flag in (("Left", "-L"), ("Right", "-R"), ("Up", "-U"), ("Down", "-D")):
        bindings.append(("bind-key", "-T", LAYOUT_TABLE, name, f"select-pane {flag} ; {stay}"))
        bindings.append(("bind-key", "-T", LAYOUT_TABLE, f"S-{name}", f"resize-pane {flag} 2 ; {stay}"))
        bindings.append(("bind-key", "-T", LAYOUT_TABLE, f"C-{name}",
                         f"{run('swap', name.lower())} ; {stay}"))
    bindings.append(("bind-key", "-T", LAYOUT_TABLE, "z", f"resize-pane -Z ; {stay}"))
    leave = run("layout-mode", "off")
    bindings.append(("bind-key", "-T", LAYOUT_TABLE, "Escape", leave))
    bindings.append(("bind-key", "-T", LAYOUT_TABLE, keymap.tmux_key(keys["board.layout_mode"]), leave))
    return bindings


def bind_keys(main: str, db_path: str, keys: dict[str, str] | None = None) -> None:
    unbind_keys()
    bindings = key_bindings(main, keys)
    _tmux_all([_cli_option(db_path), *bindings, *layout_bindings(keys),
               ("set-option", "-s", BOUND_OPTION, " ".join(b[2] for b in bindings))])


def unbind_keys() -> None:
    """Unbind what bind_keys() (or the Claude Code pane's cli_pane.bind_keys)
    bound in the root table."""
    from ccc.tui import cli_pane

    cli_pane.unbind_keys()


def set_layout_mode(on: bool, window: str | None = None) -> None:
    """The layout mode (Alt+B): the window's frame yellow, its key table on
    (for the client that pressed it), the strip shows its keys."""
    if window is None:
        main = main_pane()
        window = window_of(main) if main else None
    if not window or _board_of_window(window) is None:
        return
    if on:
        _tmux("set-option", "-w", "-t", window, LAYOUT_MODE_OPTION, "1")
        _tmux("set-option", "-w", "-t", window, "pane-border-style", f"fg={LAYOUT_COLOR}")
        _tmux("set-option", "-w", "-t", window, "pane-active-border-style", f"fg={LAYOUT_COLOR},bold")
        _tmux("switch-client", "-T", LAYOUT_TABLE)
    else:
        _tmux("set-option", "-wu", "-t", window, LAYOUT_MODE_OPTION)
        _tmux("set-option", "-w", "-t", window, "pane-border-style", f"fg={BORDER_COLOR}")
        _tmux("set-option", "-w", "-t", window, "pane-active-border-style", f"fg={ACCENT},bold")
        _tmux("switch-client", "-T", "root")


def layout_mode(window: str) -> bool:
    return _out("show-options", "-wqv", "-t", window, LAYOUT_MODE_OPTION) == "1"


def swap(window: str, direction: str) -> bool:
    """Swap the active tile with its neighbour in `direction` (only tiles:
    never with ccc, the tabs or the bar)."""
    panes = _out("list-panes", "-t", window, "-F",
                 f"#{{pane_id}} #{{pane_left}} #{{pane_top}} #{{pane_right}} #{{pane_bottom}} "
                 f"#{{pane_active}} #{{{TILE_OPTION}}}").splitlines()
    rows = []
    for line in panes:
        parts = line.split()
        if len(parts) == 7 and parts[6].isdigit():
            rows.append((parts[0], *map(int, parts[1:5]), parts[5] == "1"))
    active = next((r for r in rows if r[5]), None)
    if active is None:
        return False
    _id, left, top, right, bottom, _a = active
    cx, cy = (left + right) / 2, (top + bottom) / 2

    def ahead(r) -> bool:
        return {"left": r[3] < left, "right": r[1] > right, "up": r[4] < top, "down": r[2] > bottom}[direction]

    candidates = [r for r in rows if r is not active and ahead(r)]
    if not candidates:
        return False
    best = min(candidates, key=lambda r: abs((r[1] + r[3]) / 2 - cx) + abs((r[2] + r[4]) / 2 - cy))
    if _tmux("swap-pane", "-d", "-s", active[0], "-t", best[0]).returncode != 0:
        return False
    _tmux("select-pane", "-t", active[0])  # the moved tile keeps the keyboard: Ctrl+arrow again moves it on
    return True


def swap_panes(window: str, source: str, target: str) -> bool:
    """Swap two tiles of the window (an Alt+drag let go over another tile, #414): only tiles, never ccc, the
    tabs or the bar; the moved tile keeps the keyboard."""
    tiles = {pane["pane_id"] for pane in _panes(window) if pane[TILE_OPTION]}
    if source == target or source not in tiles or target not in tiles:
        return False
    if _tmux("swap-pane", "-d", "-s", source, "-t", target).returncode != 0:
        return False
    _tmux("select-pane", "-t", source)
    return True


def split_tile(storage, tile_id: int, kind: str) -> int:
    """A new shell tile beside ("h") or under ("v") a tile, in that tile's folder (a conversation's: its
    project) — the tile menu's Split (#414). The board keeps the rest of its shape. The new tile's id;
    ValueError when the board is full."""
    tile = storage.find_board_tile(tile_id)
    if tile is None:
        raise ValueError(_("That tile is no longer on the board."))
    board = storage.find_board(tile.board_id)
    tiles = storage.board_tiles(tile.board_id)
    if len(tiles) >= board_layout.MAX_TILES:
        raise ValueError(_("The board is full ({n} tiles).").format(n=board_layout.MAX_TILES))
    folder = tile.folder
    if not tile.is_shell:
        queue = storage.find_queue(tile.queue_id)
        folder = queue.project_path if queue is not None else None
    folder = folder or os.path.expanduser("~")
    shape = shape_for(board, tiles)
    before = {t.id for t in tiles}
    saved = storage.set_board_tiles(tile.board_id, [*[(t.id, t.queue_id, t.folder) for t in tiles],
                                                    (None, None, folder)])
    new = next(t for t in saved if t.id not in before)
    shape = board_layout.insert_tile(shape, tile_id, new.id, kind)
    storage.order_board_tiles(tile.board_id, board_layout.shape_tiles(shape))
    storage.update_board(tile.board_id, shape=board_layout.dump_shape(shape))
    sync(storage, tile.board_id)
    focus_tile(tile.board_id, tile_id=new.id)
    return new.id


def tell(client: str | None, message: str) -> None:
    """A note on the terminal that pressed the key."""
    args = ["display-message", "-d", "4000"]
    if client:
        args += ["-c", client]
    _tmux(*args, message)


def pane_tile(pane: str) -> int | None:
    value = _out("show-options", "-pqv", "-t", pane, TILE_OPTION)
    return int(value) if value.isdigit() else None


def clear_offer(pane: str) -> None:
    """The tile's resume / dismiss keys are plain keys again (until ccc sets its titles next)."""
    _tmux("set-option", "-p", "-t", pane, TILE_RESUME_OPTION, "")


def pane_queue(pane: str) -> int | None:
    value = _out("show-options", "-pqv", "-t", pane, TILE_QUEUE_OPTION)
    return int(value) if value.isdigit() else None


def pane_visible(pane: str) -> bool:
    """The pane's window is the one shown (a board in the background: no)."""
    return _out("display-message", "-p", "-t", pane, "#{window_active}") != "0"


def board_of_pane(pane: str) -> int | None:
    return _board_of_window(window_of(pane))
