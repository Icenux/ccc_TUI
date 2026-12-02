"""The Edit board window (#264; e on the board, + for a new one): the
board's name, what's on it — conversations moved here from Conversations
and shells (CLI) in a folder — in the order ticked (= the tile numbers),
and its layout. A tile smaller than Claude Code wants is warned about, not
refused. Delete board puts its conversations back into Conversations."""
from __future__ import annotations

import os

from rich.text import Text
from textual.containers import Container, Horizontal, Vertical
from textual.widgets import Button, Input, OptionList, Static
from textual.widgets.option_list import Option

from ccc import board_layout, groups, keymap, managed_sessions
from ccc.i18n import _
from ccc.tui.layout import MODAL_CSS, CccModal, ConfirmModal, queue_marker

# The layouts as Edit board and the board's menu show them (5 columns × 3 rows).
PRESET_NAMES = {
    board_layout.ONE: _("One"),
    board_layout.TWO: _("2 side by side"),
    board_layout.THREE: _("3 side by side"),
    board_layout.GRID: _("2 × 2"),
    board_layout.BIG: _("Big + 2"),
}
PRESET_PICTURES = {
    board_layout.ONE: ("┌───┐", "│   │", "└───┘"),
    board_layout.TWO: ("┌─┬─┐", "│ │ │", "└─┴─┘"),
    board_layout.THREE: ("┌┬┬┐ ", "││││ ", "└┴┴┘ "),
    board_layout.GRID: ("┌─┬─┐", "├─┼─┤", "└─┴─┘"),
    board_layout.BIG: ("┌─┬─┐", "│ ├─┤", "└─┴─┘"),
}

# (kind, value): a conversation ("q", its id) or a shell ("sh", its folder).
Key = tuple[str, object]


def home() -> str:
    return os.path.expanduser("~")


def short_path(path: str, width: int = 0) -> str:
    """The folder with ~ for home; with `width`, cut from the left (the last
    folders matter) to fit."""
    path = os.path.expanduser(path or "~")
    path = "~" + path[len(home()):] if path == home() or path.startswith(home() + os.sep) else path
    if width and len(path) > width:
        path = "…" + path[-(width - 1):]
    return path


def warning_text(preset: int, count: int, size: tuple[int, int] | None, shape: dict | None = None) -> str:
    """The note under the layouts when a tile would be cramped; "" when not
    (or the window's size isn't known)."""
    if not count or size is None or not size[0]:
        return ""
    shape = shape or board_layout.preset_shape(preset, list(range(1, count + 1)))
    area = board_layout.tile_area(*size)
    smallest = board_layout.smallest_tile(shape, *area)
    if smallest is None:
        return ""
    columns, rows = smallest
    if columns >= board_layout.MIN_TILE_COLUMNS and rows >= board_layout.MIN_TILE_ROWS:
        return ""
    return _("The terminal is {w} × {h} now: with this layout the smallest tile would be {tw} × {th} "
             "(Claude Code wants at least {mw} × {mh}). Saving works, the tiles will just be cramped: "
             "make the terminal bigger, use z, another layout or another board.").format(
        w=size[0], h=size[1], tw=columns, th=rows, mw=board_layout.MIN_TILE_COLUMNS, mh=board_layout.MIN_TILE_ROWS)


class EditBoardModal(CccModal):
    """Dismisses the board's id when saved, None when cancelled or deleted."""

    DEFAULT_CSS = MODAL_CSS.format(cls="EditBoardModal") + """
    EditBoardModal > Container {
        width: 110;
        max-width: 100%;
    }
    EditBoardModal #board-columns {
        height: auto;
    }
    EditBoardModal #board-tiles-column {
        width: 1fr;
        min-width: 40;
        height: auto;
        margin-right: 2;
    }
    EditBoardModal #board-layout-column {
        width: 40;
        min-width: 30;
        height: auto;
    }
    EditBoardModal OptionList {
        height: auto;
        max-height: 16;
        background: $ccc-background;
        border: tall $ccc-line;
    }
    EditBoardModal OptionList:focus {
        border: tall $ccc-accent;
    }
    EditBoardModal #board-warning {
        color: $ccc-warning;
        border-left: thick $ccc-warning;
        padding: 0 1;
        margin-top: 1;
        height: auto;
    }
    EditBoardModal #board-warning.-empty {
        display: none;
    }
    EditBoardModal .modal-hint {
        color: $ccc-text-muted;
        height: auto;
    }
    EditBoardModal .modal-buttons {
        margin-top: 1;
    }
    EditBoardModal #board-delete {
        dock: left;
    }
    """
    BINDINGS = [
        keymap.binding("window.cancel", "cancel", _("Cancel")),
        keymap.binding("window.save", "save", _("Save")),
    ]

    def __init__(self, storage, board_id: int | None = None, window_size: tuple[int, int] | None = None):
        super().__init__()
        self.storage = storage
        self.board_id = board_id
        self.window_size = window_size
        board = storage.find_board(board_id) if board_id is not None else None
        self.board = board
        self.preset = board.preset if board else board_layout.DEFAULT_PRESET
        tiles = storage.board_tiles(board_id) if board else []
        # What's ticked, in the order ticked: the tile numbers.
        self.chosen: list[Key] = [("q", t.queue_id) if t.queue_id is not None else ("sh", t.folder or home())
                                  for t in tiles]
        self.tile_ids: dict[Key, int] = {k: t.id for k, t in zip(self.chosen, tiles)}
        self.keys_by_option: dict[str, Key] = {}
        self.texts: dict[str, Text] = {}  # each option's text without its tick and number

    # --- what can go on the board -------------------------------------------------

    def _candidates(self) -> list:
        """Interactive conversations that aren't on another board (only they
        have a Claude Code to show)."""
        boarded = self.storage.boarded_queues()
        return [q for q in self.storage.list_queues()
                if not q.archived and q.delivery_mode.managed and boarded.get(q.id, self.board_id) == self.board_id]

    def _folders(self, queues) -> list[str]:
        folders = [home()]
        for kind, value in self.chosen:
            if kind == "sh" and value not in folders:
                folders.append(value)
        for queue in queues:
            path = os.path.expanduser(queue.project_path)
            if path not in folders:
                folders.append(path)
        return folders

    def _label(self, key: Key, text: Text) -> Text:
        ticked = key in self.chosen
        label = Text.assemble((" X " if ticked else "   ", "bold black on #87ffaf" if ticked else "on #303030"), " ")
        label.append(f"{self.chosen.index(key) + 1} " if ticked else "  ", style="bold")
        label.append_text(text)
        return label

    def _options(self) -> list:
        queues = self._candidates()
        unseen = self.storage.unseen_queue_ids()
        waiting = self.storage.queues_waiting_for_approval()
        options: list = []
        self.keys_by_option, self.texts = {}, {}
        for group, members in groups.grouped(queues, self.storage.conversation_groups(), groups.mode(self.storage)):
            if group is not None:
                options.append(Option(Text(f"▾ {group.title}", style="dim"), disabled=True))
            for queue in members:
                key = ("q", queue.id)
                marker, style = queue_marker(queue, queue.id in unseen, queue.id in waiting)
                text = Text(queue.name, style="bold")
                if marker.strip():
                    text.append(f" {marker}", style=style)
                option_id = f"q{queue.id}"
                self.keys_by_option[option_id], self.texts[option_id] = key, text
                options.append(Option(self._label(key, text), id=option_id))
        if not queues:
            options.append(Option(Text(_("No interactive conversation to move here."), style="dim"), disabled=True))
        options.append(Option(Text("CLI", style="dim"), disabled=True))
        for index, folder in enumerate(self._folders(queues)):
            key = ("sh", folder)
            text = Text.assemble(("CLI", "bold"), " · ",
                                 (_("home folder") if folder == home() else short_path(folder, 44)))
            option_id = f"sh{index}"
            self.keys_by_option[option_id], self.texts[option_id] = key, text
            options.append(Option(self._label(key, text), id=option_id))
        return options

    def _layout_options(self) -> list:
        options = []
        for preset in board_layout.PRESETS:
            picture = PRESET_PICTURES[preset]
            chosen = preset == self.preset
            style = "bold #87ffaf" if chosen else ""
            text = Text()
            for row, line in enumerate(picture):
                text.append(line, style=style or "dim")
                if row == 1:
                    text.append(f"  {preset}  ", style="bold")
                    text.append(PRESET_NAMES[preset], style=style)
                if row < 2:
                    text.append("\n")
            options.append(Option(text, id=f"preset{preset}"))
        return options

    # --- the window ---------------------------------------------------------------

    def compose(self):
        tiles_column = Vertical(
            Static(Text.assemble((_("Move to the board"), "bold"), "   ",
                                 (_("gone from Conversations · at most {n} tiles").format(n=board_layout.MAX_TILES),
                                  "dim")), classes="modal-label"),
            OptionList(*self._options(), id="board-tiles"),
            id="board-tiles-column",
        )
        layout_column = Vertical(
            Static(_("Layout"), classes="modal-label"),
            OptionList(*self._layout_options(), id="board-layouts"),
            Static(_("Tile order = the numbers on the left. A ticked conversation moves here and is gone from "
                     "Conversations; unticked (or Del on the board) it goes back. Fine-tuning: Alt+B layout mode."),
                   classes="modal-hint"),
            id="board-layout-column",
        )
        buttons = [Button(_("Cancel"), id="board-cancel"), Button(_("Save"), id="board-save", variant="success")]
        if self.board is not None:
            buttons.insert(0, Button(_("Delete board (conversations → back)"), id="board-delete", variant="error"))
        box = Container(
            Static(_("Name"), classes="modal-label"),
            Input(value=self.board.name if self.board else "", placeholder=_("e.g. shop"), id="board-name"),
            Horizontal(tiles_column, layout_column, id="board-columns"),
            Static("", id="board-warning"),
            Horizontal(*buttons, classes="modal-buttons"),
        )
        box.border_title = _("Edit board") if self.board else _("New board")
        yield box

    def on_mount(self) -> None:
        self.query_one("#board-name", Input).focus()
        self.query_one("#board-layouts", OptionList).highlighted = board_layout.PRESETS.index(self.preset)
        self._refresh_warning()

    def _refresh_tiles(self) -> None:
        """The ticks and numbers again, in place (the cursor stays)."""
        tiles = self.query_one("#board-tiles", OptionList)
        for option_id, key in self.keys_by_option.items():
            tiles.replace_option_prompt(option_id, self._label(key, self.texts[option_id]))
        self._refresh_warning()

    def _refresh_warning(self) -> None:
        text = warning_text(self.preset, len(self.chosen), self.window_size)
        warning = self.query_one("#board-warning", Static)
        warning.update(f"⚠ {text}" if text else "")
        warning.set_class(not text, "-empty")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if event.option_list.id == "board-layouts":
            self.preset = board_layout.PRESETS[event.option_index]
            layouts = self.query_one("#board-layouts", OptionList)
            for option in self._layout_options():
                layouts.replace_option_prompt(option.id, option.prompt)
            self._refresh_warning()
            return
        key = self.keys_by_option.get(event.option.id or "")
        if key is None:
            return
        if key in self.chosen:
            self.chosen.remove(key)
        elif len(self.chosen) >= board_layout.MAX_TILES:
            self.notify(_("A board has at most {n} tiles.").format(n=board_layout.MAX_TILES), severity="warning")
            return
        else:
            self.chosen.append(key)
        self._refresh_tiles()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.query_one("#board-tiles", OptionList).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "board-save":
            self.action_save()
        elif event.button.id == "board-cancel":
            self.action_cancel()
        elif event.button.id == "board-delete":
            self._delete()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_save(self) -> None:
        name = " ".join(self.query_one("#board-name", Input).value.split())
        if not name:
            self.notify(_("The board needs a name."), severity="warning")
            self.query_one("#board-name", Input).focus()
            return
        board = self.board
        if board is None:
            board = self.storage.create_board(name, self.preset)
        old_tiles = self.storage.board_tiles(board.id)
        tiles = [(self.tile_ids.get(key), value if kind == "q" else None, value if kind == "sh" else None)
                 for key in self.chosen for kind, value in [key]]
        saved = self.storage.set_board_tiles(board.id, tiles)
        changed_tiles = sorted(t.id for t in old_tiles) != sorted(t.id for t in saved)
        fields: dict = {"name": name, "preset": self.preset}
        if changed_tiles or self.preset != board.preset:
            fields["shape"] = None  # the preset's arrangement for the new tiles
        self.storage.update_board(board.id, **fields)
        kept = {t.id for t in saved}
        for tile in old_tiles:
            if tile.is_shell and tile.id not in kept:
                managed_sessions.end_shell(tile.id)
        self.dismiss(board.id)

    def _delete(self) -> None:
        board = self.board

        def answered(yes: bool) -> None:
            if not yes:
                return
            from ccc import board_tmux

            if board_tmux.available():
                board_tmux.close(self.storage, board.id)
            for tile in self.storage.delete_board(board.id):
                if tile.is_shell:
                    managed_sessions.end_shell(tile.id)
            self.dismiss(None)

        self.app.push_screen(ConfirmModal(
            _("Delete board"),
            _("Delete the board '{name}'? Its conversations go back to Conversations (nothing else is deleted); "
              "its shells end.").format(name=board.name)), answered)
