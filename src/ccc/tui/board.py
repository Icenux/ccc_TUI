"""The Board view (#264; B in Conversations): several conversations and
shells side by side, each in its own tile — the real Claude Code / shell,
as tmux panes (board_tmux). ccc keeps its menu on the left:

- BOARDS: every board, open (a tab over the tiles, running in the
  background too) or closed; Enter shows one,
- ON THE BOARD: the tiles of the board shown (number, state, name); Enter
  puts the keyboard into one, Del takes it off (back to Conversations),
- LAYOUT: the five presets (1–5 or a click); Alt+B fine-tunes in tmux.

Conversations on a board aren't listed in Conversations (they belong to
that board); opening one from elsewhere (Dashboard, Alt+N, search) brings
up its board. The board needs ccc running in its tmux (the ccc-tui
service); elsewhere this view only manages the boards."""
from __future__ import annotations

import os

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from ccc import board_layout, board_tmux, keymap, managed_sessions, tile_agents, tile_resume
from ccc.i18n import N_, _
from ccc.models import QueueStatus
from ccc.tui.board_tabs import waiting_per_board
from ccc.tui.board_edit import PRESET_NAMES, PRESET_PICTURES, EditBoardModal, short_path
from ccc.tui.layout import (ATTENTION_STYLE, DONE_STYLE, WORKING_STYLE, ConfirmModal, SidebarButton, SidebarScreen,
                            panel, queue_marker, status_text, working_frame)
from ccc.tui.prompt_presets import ALT_ZERO_CHAR

REFRESH_SECONDS = 1.0
# The board shown last: Board opens on it again.
LAST_BOARD_SETTING = "board.last"

BOARD_BUTTON = SidebarButton("sidebar-board", _("Board ({key})"), "blue", "back_to_conversations",
                             "conversations.board")
EDIT_BOARD_BUTTON = SidebarButton("sidebar-board-edit", _("Edit board ({key})"), "green", "edit_board", "board.edit")
NEW_BOARD_BUTTON = SidebarButton("sidebar-board-new", _("New board ({key})"), "teal", "new_board", "board.add")
CLOSE_BOARD_BUTTON = SidebarButton("sidebar-board-close", _("Close tab ({key})"), "default", "close_board",
                                   "board.close")


def agent_marker(found: tile_agents.AgentState) -> tuple[str, str]:
    """(icon, style) of an agent in a shell tile (#410): the same marks as a conversation's (queue_marker)."""
    if found.state == tile_agents.BLOCKED:
        return "●", ATTENTION_STYLE
    if found.state == tile_agents.WORKING:
        return working_frame(), WORKING_STYLE
    if found.state == tile_agents.DONE:
        return "●", DONE_STYLE
    if found.state == tile_agents.UNKNOWN:
        return "?", "dim"
    return "○", "dim"


AGENT_STATES = {
    tile_agents.WORKING: N_("working"),
    tile_agents.BLOCKED: N_("needs you"),
    tile_agents.DONE: N_("done"),
    tile_agents.UNKNOWN: N_("state unknown"),
}


def tmux_style(style: str) -> str:
    """A Rich style of the markers ("bold #ffd700", "bold dodger_blue1", "dim") as a tmux one."""
    parts = []
    for word in style.split():
        if word in ("bold", "dim"):
            parts.append(word)
        else:
            parts.append("fg=" + {"dodger_blue1": "colour33"}.get(word, word))
    return ",".join(parts)


def _marked(marker: str, style: str) -> str:
    """The marker in its colour, in a tmux title."""
    return f"#[{tmux_style(style)}]{marker}#[default]" if style else marker


def _escaped(text: str) -> str:
    """The user's text (names, folders) in a tmux title: never a style."""
    return text.replace("#", "##")


OFFER_MARKER = "↻"
OFFER_STYLE = "bold yellow"


def tile_title(number: int, queue, waiting: bool, unseen: bool, folder: str | None = None,
               agent: tile_agents.AgentState | None = None, offer: str | None = None,
               offer_keys: str = "") -> str:
    """A tile's title row as tmux draws it (a format: the marker in its colour): its number, state
    and name; the folder. A shell tile with an agent in it (#410) shows the agent and its state; one
    started again after a restart, what ran there before (`offer`, #412) and the keys taking it."""
    if queue is None:
        where = _escaped(short_path(folder or "~", 40))
        if agent is None and offer:
            parts = [f"{number} {_marked(OFFER_MARKER, OFFER_STYLE)} {_escaped(offer)}"]
            if offer_keys:
                parts.append(offer_keys)
            parts.append(where)
            return " · ".join(parts)
        if agent is None:
            return f"{number} $ CLI · {where}"
        parts = [f"{number} {_marked(*agent_marker(agent))} {agent.agent}"]
        if agent.state in AGENT_STATES:
            parts.append(_(AGENT_STATES[agent.state]))
        parts.append(where)
        return " · ".join(parts)
    marker, style = queue_marker(queue, unseen, waiting)
    if waiting:
        state = _("needs approval")
    elif queue.status == QueueStatus.RUNNING or queue.live_busy:
        state = _("working")
    elif queue.status != QueueStatus.IDLE:
        state = status_text(queue.status)
    else:
        state = ""
    parts = [f"{number} {_marked(marker, style)} {_escaped(queue.name)}"]
    if state:
        parts.append(state)
    parts.append(_escaped(short_path(queue.project_path, 40)))
    return " · ".join(parts)


class BoardList(DataTable):
    """The BOARDS / ON THE BOARD lists: Enter acts, a click only selects."""

    def __init__(self, **kwargs):
        super().__init__(cursor_type="row", show_header=False, **kwargs)


class BoardScreen(SidebarScreen):
    VIEW = "board"

    BINDINGS = [
        keymap.binding("screen.back", "back_to_conversations", _("Back"), show=False),
        keymap.binding("conversations.board", "back_to_conversations", _("Back")),
        keymap.binding("board.edit", "edit_board", _("Edit")),
        keymap.binding("board.add", "new_board", _("New board")),
        keymap.binding("board.remove", "remove_tile", _("Back to Conversations")),
        keymap.binding("board.close", "close_board", _("Close tab"), show=False),
        *[keymap.binding(f"board.preset{n}", f"preset({n})", _("Layout {n}").format(n=n), show=False)
          for n in board_layout.PRESETS],
        # Pressed in a tile they're tmux's (board_tmux.key_bindings); here (and clicked in the strip) ccc's.
        keymap.binding("conversations.focus_claude", "focus_tile", _("ccc ↔ board"), key_display="Alt+0"),
        keymap.binding("board.layout_mode", "layout_mode", _("Layout mode"), key_display="Alt+B"),
        keymap.binding("board.next", "switch(1)", _("Next board"), show=False),
        keymap.binding("board.prev", "switch(-1)", _("Previous board"), show=False),
        keymap.binding("board.resume", "resume_tile", _("Run again"), show=False),
        keymap.binding("board.dismiss_resume", "dismiss_resume", _("Dismiss"), show=False),
        Binding(ALT_ZERO_CHAR, "focus_tile", _("ccc ↔ board"), show=False, priority=True),
    ]

    DEFAULT_CSS = """
    BoardScreen .board-heading {
        height: 1;
        padding: 0 1;
        text-style: bold;
        color: $ccc-text-muted;
    }
    BoardScreen .board-heading-row {
        height: 1;
        margin-top: 1;
    }
    BoardScreen .board-heading-hint {
        width: 1fr;
        content-align-horizontal: right;
        color: $ccc-text-dim;
        padding-right: 1;
    }
    /* What doesn't fit between the menu and the buttons scrolls, never runs under the buttons (40 rows with
       Workflow in the menu, #394). */
    BoardScreen #sidebar-section {
        overflow-y: auto;
        scrollbar-size-vertical: 1;
    }
    BoardScreen #board-list {
        height: auto;
        max-height: 8;
    }
    BoardScreen #board-tiles {
        height: auto;
        max-height: 10;
    }
    BoardScreen #board-presets {
        height: 3;
        padding-left: 1;
    }
    BoardScreen .board-preset {
        width: 5;
        margin-right: 1;
        color: $ccc-text-dim;
    }
    BoardScreen .board-preset.-chosen {
        color: $ccc-accent;
        text-style: bold;
    }
    BoardScreen .board-preset:last-child {
        margin-right: 0;
    }
    BoardScreen .board-preset:hover {
        background: $boost;
    }
    BoardScreen #board-layout-hint {
        height: auto;
        padding: 0 1;
        color: $ccc-text-dim;
    }
    BoardScreen #board-empty {
        padding: 0 1;
        color: $ccc-text-muted;
        height: auto;
    }
    """

    def __init__(self, storage, board_id: int | None = None, queue_id: int | None = None):
        super().__init__(storage)
        # The board to show (else the last one) and a conversation to put the keyboard into.
        self._want_board = board_id
        self._focus_queue = queue_id
        self._shown_board: int | None = None  # as tmux says (ccc's pane is in its window)
        self._board_rows: list[int] = []
        self._tile_rows: list[int] = []
        self._signature: tuple | None = None
        self._zoomed = False
        self._tmux = board_tmux.available()
        self._open_ids: set[int] = set()  # the boards tmux has a window for
        self._polling = False
        # Agents the user runs in shell tiles (#410): {tile id: state} of the board shown, as the last poll saw.
        self._tile_states = tile_agents.TileStates()
        self._agents: dict[int, tile_agents.AgentState] = {}
        self._offers: dict[int, str] = {}  # shell tile → what it offers to run again (#412)

    # --- frame ------------------------------------------------------------------

    def sidebar_buttons(self):
        return [BOARD_BUTTON, EDIT_BOARD_BUTTON, NEW_BOARD_BUTTON, CLOSE_BOARD_BUTTON]

    def compose_sidebar_section(self):
        keys = self._keys()
        yield Static(_("BOARDS"), classes="board-heading")
        yield BoardList(id="board-list", classes="sidebar-list")
        yield Horizontal(Static(_("ON THE BOARD"), classes="board-heading"),
                         Static(_("{key} mode").format(key=keymap.pretty(keys["board.layout_mode"])),
                                classes="board-heading-hint"), classes="board-heading-row")
        yield BoardList(id="board-tiles", classes="sidebar-list")
        yield Static(_("LAYOUT"), classes="board-heading board-heading-row")
        yield Horizontal(*[Static("\n".join(PRESET_PICTURES[p]), id=f"board-preset-{p}", classes="board-preset")
                           for p in board_layout.PRESETS], id="board-presets")
        yield Static(_("{key} layout mode: 1–9 · arrows · Shift/Ctrl+arrows").format(
            key=keymap.pretty(keys["board.layout_mode"])), id="board-layout-hint")

    def compose_main(self):
        # Seen only while no board is shown: a shown board leaves ccc its menu's columns.
        if self._tmux:
            text = _("No board is shown. Enter in BOARDS opens one, + makes a new one.")
        else:
            text = _("A board shows its tiles in ccc's own tmux — run ccc as usual (`ccc`, the ccc-tui "
                     "service). Here you can only create and edit boards.")
        return [panel(Static(text, id="board-empty"), title=_("Board"))]

    async def on_mount(self) -> None:
        for table in self.query(BoardList):
            table.add_column("row")
        if self._tmux and (pane := os.environ.get("TMUX_PANE")):
            board_tmux.set_main_pane(pane)
        target = self._want_board or self._last_board()
        if target is None:
            boards = self.storage.list_boards()
            target = boards[0].id if boards else None
        self._refresh_lists()
        self.set_interval(REFRESH_SECONDS, self._poll)
        if target is None:
            self.call_after_refresh(self.action_new_board)
            return
        self._show(target, focus_queue=self._focus_queue)

    def _last_board(self) -> int | None:
        value = self.storage.get_setting(LAST_BOARD_SETTING, "") or ""
        if value.isdigit() and self.storage.find_board(int(value)) is not None:
            return int(value)
        return None

    # --- tmux (in a thread: dozens of tmux calls) ----------------------------------

    def _show(self, board_id: int, focus_queue: int | None = None, focus_tile: int | None = None) -> None:
        self.storage.set_setting(LAST_BOARD_SETTING, str(board_id))
        self._want_board = board_id
        if not self._tmux:
            self._shown_board = board_id
            self._refresh_lists()
            return
        db_path, keys = self.storage.db_path, keymap.current(self.storage)

        def work() -> None:
            board_tmux.reopen(self.storage, keys)
            shown = board_tmux.show(self.storage, board_id, db_path, keys)
            if shown:
                tile = focus_tile
                if focus_queue is not None:
                    tile = next((t.id for t in self.storage.board_tiles(board_id) if t.queue_id == focus_queue), None)
                if tile is not None:
                    board_tmux.focus_tile(board_id, tile_id=tile)
            self.app.call_from_thread(self._after_tmux, board_id if shown else None)

        self.run_worker(work, thread=True, group="board-tmux", exclusive=True)

    def _after_tmux(self, shown: int | None = None) -> None:
        if shown is not None:
            self._shown_board = shown
        self._signature = None
        self._republish_footer()
        self._poll()

    def _republish_footer(self) -> None:
        """ccc's pane moved to another window: the key strip there reads that
        window's option, so the keys are published again."""
        self.app._published_footer = None

    def _poll(self) -> None:
        """What tmux shows now (a tab clicked, Ctrl+PgDn, a tile moved) → the
        lists; the tiles' titles → tmux."""
        if not self._tmux:
            self._refresh_lists()
            return

        if self._polling:
            return  # the last one is still at it (tmux busy): no pile of them
        self._polling = True

        def work() -> tuple:
            shown = board_tmux.shown_board()
            windows = board_tmux.board_windows()
            if shown is not None:
                board_tmux.tidy(self.storage, shown)
                self._agents = self._shell_agents(shown, windows.get(shown))
                board_tmux.set_titles(self.storage, shown, self._titles(shown), set(self._offers))
            return shown, set(windows)

        self.run_worker(work, thread=True, group="board-poll", name="board-poll")

    def on_worker_state_changed(self, event) -> None:
        worker = event.worker
        if worker.name == "board-poll" and worker.is_finished:
            self._polling = False
        if worker.name == "board-poll" and worker.state.name == "SUCCESS" and worker.result is not None:
            shown, open_ids = worker.result
            if shown != self._shown_board:
                self._republish_footer()
            if shown is not None:
                if shown != self._want_board:
                    self.storage.set_setting(LAST_BOARD_SETTING, str(shown))
                self._want_board = shown
            self._shown_board = shown
            self._open_ids = open_ids
            self._refresh_lists()

    def _titles(self, board_id: int) -> dict[int, str]:
        unseen = self.storage.unseen_queue_ids()
        waiting = self.storage.queues_waiting_for_approval()
        keys = keymap.current(self.storage)
        offer_keys = _("{resume} run again · {dismiss} dismiss").format(
            resume=keymap.pretty(keys["board.resume"]), dismiss=keymap.pretty(keys["board.dismiss_resume"]))
        titles = {}
        for tile in self.storage.board_tiles(board_id):
            queue = self.storage.find_queue(tile.queue_id) if tile.queue_id is not None else None
            titles[tile.id] = tile_title(tile.position, queue, tile.queue_id in waiting, tile.queue_id in unseen,
                                         tile.folder, self._agents.get(tile.id) if queue is None else None,
                                         self._offers.get(tile.id), offer_keys)
        return titles

    def _shell_agents(self, board_id: int, window: str | None) -> dict[int, tile_agents.AgentState]:
        """What the agents in the board's shell tiles do (#410), and which tiles offer what ran in them before
        a restart (#412, self._offers). Runs in the poll's worker."""
        tiles = [tile for tile in self.storage.board_tiles(board_id) if tile.is_shell]
        shells = [tile.id for tile in tiles]
        if not shells:
            self._offers = {}
            return {}
        pids = managed_sessions.shell_pids()
        self._offers = {tile.id: tile_resume.label(tile.resume) for tile in tiles
                        if tile_resume.offered(tile, pids.get(tile.id))}
        processes = tile_agents.read_processes()
        active = board_tmux.active_tile(window) if window else None
        agents = {}
        for tile_id in shells:
            found = None
            if tile_id in pids:
                found = tile_agents.detect(pids[tile_id], lambda t=tile_id: managed_sessions.capture_shell(t),
                                           processes, tile_id=tile_id)
            shown = self._tile_states.update(tile_id, found, tile_id == active)
            if shown is not None:
                agents[tile_id] = shown
        return agents

    # --- the lists ------------------------------------------------------------------

    def current_board(self) -> int | None:
        return self._shown_board if self._shown_board is not None else self._want_board

    def _refresh_lists(self) -> None:
        try:
            boards_table = self.query_one("#board-list", BoardList)
            tiles_table = self.query_one("#board-tiles", BoardList)
        except NoMatches:
            return
        current = self.current_board()
        waiting_on = waiting_per_board(self.storage)
        boards = self.storage.list_boards()
        board_rows = []
        for board in boards:
            count = len(self.storage.board_tiles(board.id))
            is_open = board.id in self._open_ids if self._tmux else board.is_open
            row = Text.assemble(("▶ " if board.id == current else "  ", "bold"),
                                (board.name, "bold" if board.id == current else ""))
            row.append(f"  {count} · ", style="dim")
            # "opened", not "open": that one is the verb of the key hints ("↵ open").
            row.append(_("opened") if is_open else _("closed"), style="" if is_open else "dim")
            if waiting_on.get(board.id):
                row.append(f" ●{waiting_on[board.id]}", style="bold dodger_blue1")
            board_rows.append((board.id, row))
        tiles = self.storage.board_tiles(current) if current is not None else []
        unseen = self.storage.unseen_queue_ids()
        approvals = self.storage.queues_waiting_for_approval()
        tile_rows = []
        for tile in tiles:
            if tile.queue_id is None:
                agent = self._agents.get(tile.id)
                offer = self._offers.get(tile.id)
                if agent is None and offer:
                    text = Text.assemble((f"{tile.position} ", "dim"), (OFFER_MARKER, OFFER_STYLE), " ",
                                         (offer, "bold"), " · ", (short_path(tile.folder or "~", 18), "dim"))
                elif agent is None:
                    text = Text.assemble((f"{tile.position} ", "dim"), ("$ ", "bold"), "CLI · ",
                                         (short_path(tile.folder or "~", 18), "dim"))
                else:
                    text = Text.assemble((f"{tile.position} ", "dim"), agent_marker(agent), " ",
                                         (agent.agent, "bold"), " · ", (short_path(tile.folder or "~", 18), "dim"))
            else:
                queue = self.storage.find_queue(tile.queue_id)
                if queue is None:
                    continue
                marker, style = queue_marker(queue, queue.id in unseen, queue.id in approvals)
                text = Text.assemble((f"{tile.position} ", "dim"), (marker, style), " ", (queue.name, "bold"))
            tile_rows.append((tile.id, text))
        board = self.storage.find_board(current) if current is not None else None
        signature = (tuple((i, t.plain) for i, t in board_rows), tuple((i, t.plain) for i, t in tile_rows),
                     board.preset if board else None)
        if signature == self._signature:
            return
        self._signature = signature
        self._fill(boards_table, board_rows, self._board_rows, current)
        self._board_rows = [i for i, _t in board_rows]
        self._fill(tiles_table, tile_rows, self._tile_rows, None)
        self._tile_rows = [i for i, _t in tile_rows]
        for preset in board_layout.PRESETS:
            try:
                widget = self.query_one(f"#board-preset-{preset}", Static)
            except NoMatches:
                continue
            widget.set_class(board is not None and board.preset == preset, "-chosen")
            widget.tooltip = f"{preset} {PRESET_NAMES[preset]}"

    @staticmethod
    def _fill(table: DataTable, rows: list[tuple[int, Text]], old: list[int], select: int | None) -> None:
        cursor = old[table.cursor_row] if old and 0 <= table.cursor_row < len(old) else select
        table.clear()
        for _id, text in rows:
            table.add_row(text)
        ids = [i for i, _t in rows]
        if cursor in ids:
            table.move_cursor(row=ids.index(cursor))

    def _selected(self, table_id: str, rows: list[int]) -> int | None:
        table = self.query_one(table_id, BoardList)
        return rows[table.cursor_row] if rows and 0 <= table.cursor_row < len(rows) else None

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        if event.data_table.id == "board-list":
            board_id = self._board_rows[event.cursor_row] if event.cursor_row < len(self._board_rows) else None
            if board_id is not None:
                self._show(board_id)
        elif event.data_table.id == "board-tiles":
            tile_id = self._tile_rows[event.cursor_row] if event.cursor_row < len(self._tile_rows) else None
            board_id = self.current_board()
            if tile_id is not None and board_id is not None and self._tmux:
                self.run_worker(lambda: board_tmux.focus_tile(board_id, tile_id=tile_id), thread=True,
                                group="board-tmux")

    def on_click(self, event) -> None:
        widget_id = getattr(event.widget, "id", None) or ""
        # No super().on_click(): Textual calls the handler of every class in the MRO itself — calling it here
        # too handled each click twice (on the Dashboard that opened two Update windows).
        if widget_id.startswith("board-preset-"):
            self.action_preset(int(widget_id.removeprefix("board-preset-")))

    # --- actions ----------------------------------------------------------------------

    def action_key_help(self) -> None:
        from ccc.tui.help import HelpScreen

        self.app.push_screen(HelpScreen("board"))

    def action_back_to_conversations(self) -> None:
        self.action_goto("conversations")

    def action_focus_tile(self) -> None:
        board_id = self.current_board()
        if board_id is not None and self._tmux:
            self.run_worker(lambda: board_tmux.focus_tile(board_id), thread=True, group="board-tmux")

    def action_layout_mode(self) -> None:
        if self._tmux:
            self.run_worker(lambda: board_tmux.set_layout_mode(True), thread=True, group="board-tmux")

    def action_switch(self, step: int) -> None:
        if not self._tmux:
            return
        target = board_tmux.neighbour(self.storage, step)
        if target is not None:
            self._show(target)

    def action_preset(self, preset: int) -> None:
        board_id = self.current_board()
        if board_id is None:
            return
        self.storage.update_board(board_id, preset=preset, shape=None)
        self._signature = None
        self._refresh_lists()
        if self._tmux:
            self.run_worker(lambda: board_tmux.relayout(self.storage, board_id), thread=True, group="board-tmux")

    def action_remove_tile(self) -> None:
        tile_id = self._selected("#board-tiles", self._tile_rows)
        if tile_id is None:
            return
        tile = self.storage.find_board_tile(tile_id)
        if tile is not None and tile.is_shell and self._tmux:
            # A conversation only goes back to Conversations; a shell ends,
            # with whatever runs in it: ask first.
            def answered(yes: bool) -> None:
                if yes:
                    self._remove_tile(tile_id)

            self.app.push_screen(ConfirmModal(
                _("Close shell"), _("Close this shell? Whatever is running in it ends.")), answered)
            return
        self._remove_tile(tile_id)

    def _offered_tile(self) -> int | None:
        """The selected tile in ON THE BOARD, when it offers what ran in it before a restart (#412)."""
        tile_id = self._selected("#board-tiles", self._tile_rows)
        if tile_id is None or tile_id not in self._offers:
            self.notify(_("The selected tile has nothing to run again (↻)."), severity="warning")
            return None
        return tile_id

    def action_resume_tile(self) -> None:
        tile_id = self._offered_tile()
        if tile_id is None:
            return

        def work() -> None:
            try:
                tile_resume.resume(self.storage, tile_id)
            except tile_resume.ResumeError as error:
                self.app.call_from_thread(self.notify, str(error), severity="warning")
                return
            self._offers.pop(tile_id, None)
            self.app.call_from_thread(self._after_tmux)

        self.run_worker(work, thread=True, group="board-resume")

    def action_dismiss_resume(self) -> None:
        tile_id = self._offered_tile()
        if tile_id is None:
            return
        tile_resume.dismiss(self.storage, tile_id)
        self._offers.pop(tile_id, None)
        self._signature = None
        if self._tmux:
            self._after_tmux()
        else:
            self._refresh_lists()

    def _remove_tile(self, tile_id: int) -> None:
        if self._tmux:
            # A group of its own: closing the question brings this screen
            # back (on_screen_resume), whose _show is exclusive in
            # "board-tmux" and would cancel this one before it started.
            # board_tmux runs them one after the other anyway.
            self.run_worker(lambda: (board_tmux.remove_tile(self.storage, tile_id),
                                     self.app.call_from_thread(self._after_tmux)), thread=True, group="board-remove")
        else:
            self.storage.remove_board_tile(tile_id)
            self._signature = None
            self._refresh_lists()

    def action_close_board(self) -> None:
        board_id = self.current_board()
        if board_id is None or not self._tmux:
            return

        def work() -> None:
            board_tmux.close(self.storage, board_id)
            others = board_tmux.open_boards(self.storage)
            self.app.call_from_thread(self._after_close, others[0].id if others else None)

        self.run_worker(work, thread=True, group="board-tmux", exclusive=True)

    def _after_close(self, next_board: int | None) -> None:
        if next_board is not None:
            self._show(next_board)
        else:
            self._shown_board = None
            self._signature = None
            self._refresh_lists()

    def window_size(self) -> tuple[int, int] | None:
        size = self.app.size
        return (size.width, size.height) if size.width else None

    def _edit(self, board_id: int | None) -> None:
        # The whole window's size (ccc is only its menu here), for the warning about small tiles.
        size = None
        if self._tmux and (main := board_tmux.main_pane()) is not None:
            size = board_tmux.window_size(board_tmux.window_of(main))
            # The window needs more than the menu's columns: ccc gets the whole window before it opens
            # (laid out in 32 columns first, its lists would have no room at all).
            self._zoomed = board_tmux.zoom_main(True) or self._zoomed

        def closed(saved: int | None) -> None:
            # on_screen_resume shows the board too; board_tmux does one show at a time,
            # and a second one finds the board shown already.
            self._signature = None
            if saved is not None:
                self._show(saved)
            elif self.storage.find_board(self.current_board() or 0) is None:
                boards = self.storage.list_boards()
                self._want_board = boards[0].id if boards else None
                self._shown_board = None
                self._refresh_lists()

        self.app.push_screen(EditBoardModal(self.storage, board_id, size or self.window_size()), closed)

    def action_edit_board(self) -> None:
        board_id = self.current_board()
        if board_id is None:
            self.action_new_board()
            return
        self._edit(board_id)

    def action_new_board(self) -> None:
        self._edit(None)

    def open_conversation(self, queue_id: int) -> None:
        board_id = self.storage.boarded_queues().get(queue_id)
        if board_id is not None:
            self._show(board_id, focus_queue=queue_id)
            return
        super().open_conversation(queue_id)

    # --- leaving --------------------------------------------------------------------

    def _covered_by_dialog(self) -> bool:
        stack = self.app.screen_stack
        if self not in stack:
            return False
        above = stack[stack.index(self) + 1:]
        return bool(above) and all(isinstance(screen, ModalScreen) for screen in above)

    def on_screen_suspend(self) -> None:
        if not self._tmux:
            return
        from ccc.tui.context_menu import ContextMenu

        if isinstance(self.app.screen_stack[-1], ContextMenu):
            return  # the right button's menu fits ccc's column: the board stays as it is
        if self._covered_by_dialog():
            # A dialog needs more than the menu's columns: ccc gets the whole window meanwhile.
            self._zoomed = board_tmux.zoom_main(True) or self._zoomed
            return
        board_tmux.hide(self.storage)
        self._republish_footer()

    def on_screen_resume(self) -> None:
        super().on_screen_resume()
        if not self._tmux:
            return
        if self._zoomed:
            board_tmux.zoom_main(False)
            self._zoomed = False
        if self._want_board is not None:
            self._show(self._want_board)

    def on_unmount(self) -> None:
        if self._tmux:
            board_tmux.hide(self.storage)
            self._republish_footer()
