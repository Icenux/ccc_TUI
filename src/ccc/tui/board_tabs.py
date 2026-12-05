"""`python -m ccc.tui.board_tabs DB_PATH` — the tab row at the top of a
board's window (#264, board_tmux): every open board as a tab (its name,
its tiles, ●N when conversations on it need you), this window's board
highlighted. A click on a tab shows that board, × closes its tab (the
conversations go on), "+ open a board" puts the keyboard into ccc's list
of boards. Only this row, not a second ccc."""
from __future__ import annotations

import os
import sys

from rich.text import Text
from textual.app import App
from textual.containers import Horizontal
from textual.widgets import Static

from ccc import attention, board_tmux, keymap, tmux
from ccc.i18n import _
from ccc.storage import Storage
from ccc.tui import theme

REFRESH_SECONDS = 1.0


def waiting_per_board(storage) -> dict[int, int]:
    """board id → how many of its conversations wait for you (ccc.attention): the ● count of a board's tab, and of
    its row in the Board view's list."""
    boarded = storage.boarded_queues()
    waiting: dict[int, int] = {}
    for item in attention.waiting(storage):
        board = boarded.get(item.queue_id)
        if board is not None:
            waiting[board] = waiting.get(board, 0) + 1
    return waiting


def tab_text(name: str, tiles: int, waiting: int, current: bool) -> Text:
    text = Text(f" {name} ", style=f"bold {theme.KEY_TEXT} on {theme.ACCENT}" if current else "bold")
    text.append(f"{tiles} ", style="dim" if not current else f"{theme.KEY_TEXT} on {theme.ACCENT}")
    if waiting:
        text.append(f"●{waiting} ", style="bold blue")
    return text


class BoardTabs(App):
    CSS = """
    Screen {
        background: $panel;
    }
    #tabs {
        height: 1;
    }
    .tab {
        width: auto;
        margin-right: 1;
    }
    .tab-close {
        width: auto;
        margin-right: 2;
        color: $text-muted;
    }
    .tab:hover, .tab-close:hover, #tab-open:hover {
        background: $boost;
    }
    #tab-open {
        width: auto;
        color: $text-muted;
    }
    #tab-hint {
        width: 1fr;
        content-align-horizontal: right;
        color: $text-muted;
        padding-right: 1;
    }
    """
    ENABLE_COMMAND_PALETTE = False

    def __init__(self, db_path: str):
        super().__init__()
        self.db_path = db_path
        self.storage = Storage(db_path)
        self._shown: tuple | None = None
        self.register_theme(theme.THEME)
        self.theme = theme.NAME

    def get_theme_variable_defaults(self) -> dict[str, str]:
        return theme.VARIABLES

    def compose(self):
        yield Horizontal(id="tabs")

    async def on_mount(self) -> None:
        await self.refresh_tabs()
        self.set_interval(REFRESH_SECONDS, self.refresh_tabs)

    def own_board(self) -> int | None:
        pane = os.environ.get("TMUX_PANE")
        return board_tmux.board_of_pane(pane) if pane else None

    async def refresh_tabs(self) -> None:
        pane = os.environ.get("TMUX_PANE")
        if self._shown is not None and pane and not board_tmux.pane_visible(pane):
            return  # a board in the background: nobody sees its tabs
        boards = board_tmux.open_boards(self.storage)
        waiting = waiting_per_board(self.storage)
        own = self.own_board()
        keys = keymap.current(self.storage)
        hint = _("{prev}/{next} switch").format(prev=keymap.pretty(keys["board.prev"]),
                                                  next=keymap.pretty(keys["board.next"]))
        rows = tuple((b.id, b.name, len(self.storage.board_tiles(b.id)), waiting.get(b.id, 0), b.id == own)
                     for b in boards)
        if (rows, hint) == self._shown:
            return
        self._shown = (rows, hint)
        row = self.query_one("#tabs", Horizontal)
        await row.remove_children()
        widgets = []
        for board_id, name, tiles, count, current in rows:
            widgets.append(Static(tab_text(name, tiles, count, current), id=f"tab-{board_id}", classes="tab"))
            widgets.append(Static("×", id=f"close-{board_id}", classes="tab-close"))
        widgets.append(Static(_("+ open a board"), id="tab-open"))
        widgets.append(Static(hint, id="tab-hint"))
        await row.mount_all(widgets)

    def on_click(self, event) -> None:
        widget_id = getattr(event.widget, "id", None) or ""
        if widget_id.startswith("tab-") and widget_id[4:].isdigit():
            board_tmux.show(self.storage, int(widget_id[4:]), self.db_path, keymap.current(self.storage))
        elif widget_id.startswith("close-") and widget_id[6:].isdigit():
            board_tmux.close(self.storage, int(widget_id[6:]))
        elif widget_id == "tab-open":
            main = board_tmux.main_pane()
            if main is not None:
                import subprocess

                subprocess.run(tmux.own("select-pane", "-t", main), capture_output=True)
            return
        else:
            return
        self._shown = None


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: python -m ccc.tui.board_tabs DB_PATH")
    BoardTabs(sys.argv[1]).run()


if __name__ == "__main__":
    main()
