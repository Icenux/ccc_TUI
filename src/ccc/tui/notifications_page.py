"""The Notifications view (I, #268): every notification ccc kept (ccc.local_notify) — what Telegram / Discord got,
also when neither is set up. Newest on top, the selected one in full below; what came since you last looked is
marked ●, and opening the view marks it read. Del deletes one, x every one (asks), e chooses what is kept and
where it is shown."""
from __future__ import annotations

from datetime import datetime

from rich.text import Text
from textual.containers import VerticalScroll
from textual.widgets import DataTable, Static

from ccc import keymap, local_notify
from ccc.i18n import _
from ccc.notify import CATEGORIES
from ccc.tui import theme
from ccc.tui.layout import ConfirmModal, SidebarScreen

REFRESH_SECONDS = 2.0
LINE_CHARS = 120


def when(at: str, today: datetime | None = None) -> str:
    """"14:05" today, "2026-12-07 14:05" before."""
    moment = datetime.fromisoformat(at)
    today = today or datetime.now()
    return moment.strftime("%H:%M") if moment.date() == today.date() else moment.strftime("%Y-%m-%d %H:%M")


def kind(category: str) -> str:
    return next((_(label) for key, label, _hint, _default in CATEGORIES if key == category), category or "—")


class NotificationsScreen(SidebarScreen):
    VIEW = "notifications"

    BINDINGS = [
        keymap.binding("screen.back", "back", _("Back"), show=False),
        keymap.binding("notifications.delete", "delete", _("Delete")),
        keymap.binding("notifications.clear", "clear", _("Delete all")),
        keymap.binding("notifications.settings", "settings_local", _("What and where")),
    ]

    DEFAULT_CSS = """
    NotificationsScreen #main {
        padding: 0 1;
    }
    NotificationsScreen #notifications-head {
        height: 2;
        padding: 1 0 0 0;
        color: $ccc-text-muted;
        text-style: bold;
    }
    NotificationsScreen #notifications-table {
        height: 60%;
        background: transparent;
    }
    NotificationsScreen #notifications-table > .datatable--cursor {
        background: $ccc-selection;
        color: $ccc-accent;
        text-style: bold;
    }
    NotificationsScreen #notifications-detail-box {
        height: 1fr;
        border-top: solid $ccc-line;
        padding: 0 1;
    }
    NotificationsScreen #notifications-foot {
        height: auto;
        color: $ccc-text-muted;
    }
    """

    def __init__(self, storage):
        super().__init__(storage)
        self._rows: list[dict] = []

    def compose_main(self):
        yield Static(id="notifications-head")
        yield DataTable(id="notifications-table")
        yield VerticalScroll(Static(id="notifications-detail"), id="notifications-detail-box")
        yield Static(id="notifications-foot")

    def on_mount(self) -> None:
        table = self.query_one("#notifications-table", DataTable)
        table.cursor_type = "row"
        table.zebra_stripes = False
        for title in ("", _("WHEN"), _("KIND"), _("NOTIFICATION")):
            table.add_column(title)
        self.refresh_page()
        # Seen now: the marks stay until the view is opened again.
        self.storage.mark_notifications_read()
        table.focus()
        self.set_interval(REFRESH_SECONDS, self._poll)

    def _poll(self) -> None:
        if self.app.screen is self:
            self.refresh_page()

    def notifications_changed(self) -> None:
        """The app has shown new ones (CCContinueApp.show_notifications): they are read, you are looking."""
        self.refresh_page()
        self.storage.mark_notifications_read()

    def selected(self) -> dict | None:
        table = self.query_one("#notifications-table", DataTable)
        if not self._rows or not 0 <= table.cursor_row < len(self._rows):
            return None
        return self._rows[table.cursor_row]

    def refresh_page(self) -> None:
        found = self.storage.list_notifications()
        if [(r["id"], r["read"]) for r in found] != [(r["id"], r["read"]) for r in self._rows]:
            self._show(found)

    def _show(self, found: list[dict]) -> None:
        table = self.query_one("#notifications-table", DataTable)
        keep = (self.selected() or {}).get("id")
        row = table.cursor_row
        table.clear()
        self._rows = found
        now = datetime.now()
        for item in found:
            first = item["text"].splitlines()[0] if item["text"] else ""
            style = "bold" if not item["read"] else ""
            table.add_row(Text("●", style=theme.ACCENT) if not item["read"] else "",
                          Text(when(item["at"], now), style=theme.TEXT_MUTED),
                          Text(kind(item["category"]), style=theme.TEXT_MUTED),
                          Text(first[:LINE_CHARS], style=style), key=str(item["id"]))
        ids = [r["id"] for r in found]
        if keep in ids:
            table.move_cursor(row=ids.index(keep))
        elif found:
            table.move_cursor(row=min(max(row, 0), len(found) - 1))
        self._show_detail()
        unread = sum(1 for r in found if not r["read"])
        summary = _("{n} kept").format(n=len(found)) + (
            "  ·  " + _("{n} new").format(n=unread) if unread else "")
        self.query_one("#notifications-head", Static).update(Text.assemble(
            (_("NOTIFICATIONS"), "bold"), "   ", (summary, theme.TEXT_MUTED)))
        keys = keymap.current(self.storage)
        self.query_one("#notifications-foot", Static).update(Text.assemble(
            ("↑↓", "bold"), " ", _("move"), "     ",
            (keymap.pretty(keys["notifications.delete"]), "bold"), " ", _("delete"), "     ",
            (keymap.pretty(keys["notifications.clear"]), "bold"), " ", _("delete all"), "     ",
            (keymap.pretty(keys["notifications.settings"]), "bold"), " ", _("what and where"), style=theme.TEXT_MUTED))

    def _show_detail(self) -> None:
        item = self.selected()
        detail = self.query_one("#notifications-detail", Static)
        if item is None:
            detail.update(Text(_("No notifications yet. What ccc tells Telegram / Discord — a finished queue, "
                                 "a tool to approve, a usage limit — shows up here, also without them."),
                               style=theme.TEXT_MUTED))
            return
        detail.update(Text.assemble(
            (local_notify.title(item["category"]), "bold"), "   ",
            (datetime.fromisoformat(item["at"]).strftime("%Y-%m-%d %H:%M:%S"), theme.TEXT_MUTED), "\n\n",
            item["text"]))

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._show_detail()

    def action_delete(self) -> None:
        item = self.selected()
        if item is not None:
            self.storage.delete_notifications([item["id"]])
            self.refresh_page()

    def action_clear(self) -> None:
        if not self._rows:
            return

        def answered(yes: bool | None) -> None:
            if yes:
                self.storage.delete_notifications()
                self.refresh_page()

        self.app.push_screen(ConfirmModal(_("Delete notifications"),
                                          _("Delete every notification kept in ccc ({n})?").format(n=len(self._rows))),
                             answered)

    def action_settings_local(self) -> None:
        from ccc.tui.notify_categories import NotifyCategoriesModal

        self.app.push_screen(NotifyCategoriesModal(self.storage, local_notify.CHANNEL))
