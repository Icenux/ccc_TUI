"""The right mouse button in ccc's TUI (#414): a menu at the pointer with what can be done here.

Its items are the keys the screen has right now for what is focused (Textual's active bindings — the same
list the key strip shows, then the rest), each with its key on the right: no second list of actions that
could drift away from the keys, and the menu teaches them. A key changed in `ccc keys` shows as changed.
A right click on a row of a list selects that row first, so the menu is about it.

The menu takes the mouse (click an item; a click elsewhere or Esc closes it) and the keyboard (↑ ↓, Enter,
Esc, or the item's key). It opens where the pointer is and stays inside the screen.

CCContinueApp._right_click routes the right button here (open_menu): the widgets never see it, so a right
click never does what a left click would (open the row). A double click opens a row as Enter does (Textual's
lists select on a click of the highlighted row), and a click on a key in a hint line presses it (click_hint)."""
from __future__ import annotations

from dataclasses import dataclass

from rich.cells import cell_len
from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, ListView, OptionList
from textual.widgets.option_list import Option

from ccc import keymap
from ccc.i18n import _
from ccc.tui import theme

# Keys that move around, close or switch views: everywhere, so not what a menu about this place offers.
_SKIP_IDS = ("views.", "screen.back", "window.cancel", "app.", "conversations.preset")
_SKIP_KEYS = {"up", "down", "left", "right", "tab", "shift+tab", "escape", "pageup", "pagedown", "home", "end"}
MAX_ITEMS = 24
MAX_WIDTH = 72


def _shorten(text: str, room: int) -> str:
    return text if cell_len(text) <= room else text[:room - 1].rstrip() + "…"


@dataclass
class Item:
    label: str
    key: str  # as shown (the user's key)
    raw: str  # the key itself, as Textual names it
    action: str
    node: object  # the widget / screen whose binding it is
    shown: bool  # in the key strip


def items(app, screen=None) -> list[Item]:
    """What the menu offers on `screen` (the app's current one) for what is focused there: the bindings the
    key strip shows first, then the screen's other ones — enabled ones with a description, one per action."""
    screen = screen or app.screen
    found: list[Item] = []
    seen: set[str] = set()
    for key, (node, binding, enabled, _tooltip) in screen.active_bindings.items():
        if _opens(node, binding) and enabled:
            # A list's Enter (Textual's "Select"): first, as what a double click does too.
            found.insert(0, Item(_("Open"), app.get_key_display(binding), key, binding.action, node, True))
            seen.add(binding.action)
            continue
        if not enabled or binding.action in seen or not _offered(binding):
            continue
        seen.add(binding.action)
        found.append(Item(_label(binding), app.get_key_display(binding), key, binding.action, node, binding.show))
    found.sort(key=lambda item: not item.shown)  # stable: Open, the strip's order, then the rest
    return found[:MAX_ITEMS]


def _opens(node, binding: Binding) -> bool:
    """Enter of a list with rows: open what is selected."""
    if binding.action not in ("select_cursor", "select") or not isinstance(node, (DataTable, OptionList, ListView)):
        return False
    if isinstance(node, DataTable):
        return node.row_count > 0
    if isinstance(node, OptionList):
        return node.option_count > 0
    return len(node.children) > 0


def _offered(binding: Binding) -> bool:
    """ccc's own keys (in `ccc keys`) and what the key strip shows — not the widgets' built-in movement
    (Page Left, Top, Copy …), the views and the frame's hidden keys that work everywhere, or the nine
    preset prompts."""
    if binding.key in _SKIP_KEYS or binding.action in ("app.quit", "quit"):
        return False
    if binding.id and binding.id.startswith(_SKIP_IDS):
        return False
    if binding.id in _frame_hidden():
        return binding.show
    if binding.id and binding.id in keymap.BY_ID:
        return True
    return bool(binding.show and binding.description)


def _frame_hidden() -> set[str]:
    """The keys every view's frame has without showing them (layout.SidebarScreen): not about this place."""
    from ccc.tui.layout import SidebarScreen

    return {b.id for b in SidebarScreen.BINDINGS if isinstance(b, Binding) and b.id and not b.show}


def _label(binding: Binding) -> str:
    """The key's longer description (as in `ccc keys`) when it has one, else the strip's word."""
    action = keymap.BY_ID.get(binding.id or "")
    return keymap.label(action) if action is not None else binding.description


class ContextMenu(ModalScreen):
    """The menu itself; dismisses with the chosen Item (None: closed)."""

    DEFAULT_CSS = """
    ContextMenu {
        background: transparent;
        align: left top;
    }
    ContextMenu > Vertical {
        width: auto;
        height: auto;
        max-width: 72;
        background: $panel;
        border: round $ccc-line;
        padding: 0;
    }
    ContextMenu OptionList {
        width: auto;
        height: auto;
        max-height: 26;
        border: none;
        padding: 0;
        background: $panel;
    }
    """
    BINDINGS = [keymap.binding("window.cancel", "close", show=False)]

    def __init__(self, entries: list[Item], at: tuple[int, int]):
        super().__init__()
        self.entries = entries
        self.at = at

    def compose(self):
        # As wide as the longest item, but inside the screen (ccc's 32 columns beside a board): a long
        # label is shortened (…), the key on the right always shows.
        keys = max((cell_len(e.key) for e in self.entries), default=1)
        room = max(12, min(MAX_WIDTH, self.app.size.width) - 4 - keys - 2)
        labels = [_shorten(e.label, room) for e in self.entries]
        width = max((cell_len(label) for label in labels), default=10)
        options = []
        for label, entry in zip(labels, self.entries):
            text = Text(label + " " * (width - cell_len(label) + 2 + keys - cell_len(entry.key)))
            text.append(entry.key, style=f"bold {theme.ACCENT}")
            options.append(Option(text))
        with Vertical(id="context-menu"):
            yield OptionList(*options, id="context-options")

    def on_mount(self) -> None:
        box = self.query_one("#context-menu")
        listing = self.query_one(OptionList)
        listing.highlighted = 0 if self.entries else None
        listing.focus()
        self.call_after_refresh(self._place, box)

    def _place(self, box) -> None:
        """At the pointer, moved back inside the screen when it would stick out."""
        x, y = self.at
        width, height = box.outer_size
        screen_width, screen_height = self.size
        x = max(0, min(x, screen_width - width))
        y = max(0, min(y, screen_height - height))
        box.styles.offset = (x, y)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.dismiss(self.entries[event.option_index])

    def on_key(self, event: events.Key) -> None:
        """An item's own key runs it from the menu too."""
        if event.key in ("up", "down", "enter", "escape", "home", "end", "pageup", "pagedown"):
            return
        for entry in self.entries:
            if event.key == entry.raw:
                event.stop()
                self.dismiss(entry)
                return

    def on_mouse_up(self, event: events.MouseUp) -> None:
        box = self.query_one("#context-menu")
        if not box.region.contains(event.screen_x, event.screen_y):
            self.dismiss(None)  # a click beside the menu closes it

    def action_close(self) -> None:
        self.dismiss(None)


# --- the right button ----------------------------------------------------------------------------------


def select_under(app, x: int, y: int):
    """Put the cursor of the list under (x, y) on the row there (without opening it) and focus the list; the
    widget under the pointer."""
    try:
        widget, _region = app.screen.get_widget_at(x, y)
    except Exception:  # noqa: BLE001 — NoWidget: nothing there
        return None
    meta = app.screen.get_style_at(x, y).meta
    listing = widget
    while listing is not None and not isinstance(listing, (DataTable, OptionList, ListView)):
        listing = listing.parent
    if isinstance(listing, DataTable) and "row" in meta and meta["row"] >= 0 and listing.row_count:
        column = meta.get("column", 0) if listing.cursor_type == "cell" else listing.cursor_column
        listing.cursor_coordinate = listing.cursor_coordinate.__class__(meta["row"], max(column, 0))
    elif isinstance(listing, OptionList) and isinstance(meta.get("option"), int):
        listing.highlighted = meta["option"]
    elif isinstance(listing, ListView):
        item = widget
        while item is not None and item.parent is not listing:
            item = item.parent
        if item is not None and item in listing.children:
            listing.index = list(listing.children).index(item)
    target = listing or widget
    if target is not None and target.focusable and app.screen.focused is not target:
        target.focus()
    return widget


def wants_mouse(widget) -> bool:
    """A widget that hands the mouse to a program (a terminal in ccc) keeps the right button."""
    while widget is not None:
        if getattr(widget, "TAKES_RIGHT_CLICK", False):
            return True
        widget = widget.parent
    return False


async def open_menu(app, x: int, y: int) -> None:
    """The right button went up at (x, y): select what's under it, then the menu; run what was chosen."""
    if isinstance(app.screen, ContextMenu):
        return
    select_under(app, x, y)
    entries = items(app)
    if not entries:
        return

    async def chosen(entry: Item | None) -> None:
        if entry is not None:
            await app.run_action(entry.action, entry.node)

    app.push_screen(ContextMenu(entries, (x, y)), chosen)


# --- a click on a key in a hint line ----------------------------------------------------------------------

_SEPARATORS = " ·/,()[]:;"


def word_at(line: str, x: int) -> str:
    """The word of `line` under column x (words end at spaces, · and /)."""
    if not 0 <= x < len(line) or line[x] in _SEPARATORS:
        return ""
    start, end = x, x
    while start > 0 and line[start - 1] not in _SEPARATORS:
        start -= 1
    while end < len(line) and line[end] not in _SEPARATORS:
        end += 1
    return line[start:end]


def is_hint(widget) -> bool:
    """The key lines under dialogs and panels ("y / Enter yes · n / Esc no"): Statics with a *hint class."""
    return widget is not None and any(name.endswith("hint") for name in widget.classes)


async def click_hint(app, widget, x: int, y: int) -> bool:
    """A click on a key in a hint line presses it: the screen's binding shown as that word runs (#414).
    True when one did."""
    try:
        line = widget.render_line(y).text
    except Exception:  # noqa: BLE001 — not rendered (yet)
        return False
    word = word_at(line, x)
    if not word:
        return False
    for node, binding, enabled, _tooltip in app.screen.active_bindings.values():
        if enabled and word in (app.get_key_display(binding), keymap.pretty(binding.key)):
            await app.run_action(binding.action, node)
            return True
    return False
