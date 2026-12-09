"""ccc's own notification window (#268): a box in the top right corner of whatever ccc shows, drawn by ccc
itself, so it is the same on the desktop and in a terminal over SSH. New ones go on top, at most MAX_SHOWN
at once; each one closes after SECONDS, a click on it opens the Notifications view (I)."""
from __future__ import annotations

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import Static

from ccc import local_notify
from ccc.i18n import _

SECONDS = 10.0
MAX_SHOWN = 3
BODY_LINES = 4
WIDTH = 48

STACK_ID = "ccc-popups"


class NotificationPopup(Static):
    DEFAULT_CSS = """
    NotificationPopup {
        width: 100%;
        height: auto;
        max-height: 8;
        margin-bottom: 1;
        padding: 0 1;
        background: $panel;
        color: $foreground;
        border: round $accent;
        border-title-color: $accent;
        border-title-style: bold;
        border-subtitle-color: $text-muted;
    }
    NotificationPopup.-urgent {
        border: heavy $warning;
        border-title-color: $warning;
    }
    NotificationPopup:hover {
        background: $boost;
    }
    """

    def __init__(self, heading: str, text: str, urgent: bool = False):
        lines = text.strip().splitlines() or [""]
        if len(lines) > BODY_LINES:
            lines = lines[:BODY_LINES - 1] + ["…"]
        super().__init__(Text("\n".join(lines)), classes="-urgent" if urgent else "")
        self.border_title = f"🔔 {heading}"
        self.border_subtitle = _("I · all notifications")
        self.heading = heading
        self.text = text

    def on_mount(self) -> None:
        self.set_timer(SECONDS, self.remove)

    def on_click(self) -> None:
        stack = self.parent
        if stack is not None:
            stack.remove()
        goto = getattr(self.app.screen, "action_goto", None)
        if goto is not None:
            goto("notifications")


class NotificationStack(Vertical):
    DEFAULT_CSS = """
    NotificationStack {
        overlay: screen;
        position: absolute;
        width: 48;
        max-width: 100%;
        height: auto;
        background: transparent;
    }
    """

    def on_mount(self) -> None:
        self.place()
        self.set_interval(1.0, self._tick)

    def place(self) -> None:
        """Top right: one cell from the screen's top and right edge."""
        width = self.screen.size.width
        self.styles.offset = (max(0, width - WIDTH - 1), 1)

    def _tick(self) -> None:
        if not self.children:
            self.remove()
        else:
            self.place()


def show(screen, heading: str, text: str, category: str) -> NotificationPopup:
    """Puts one more notification on top of the screen's stack (made when there is none)."""
    try:
        stack = screen.query_one(f"#{STACK_ID}", NotificationStack)
    except Exception:
        stack = NotificationStack(id=STACK_ID)
        screen.mount(stack)
    else:
        stack.place()
    popup = NotificationPopup(heading, text, urgent=local_notify.urgent(category))
    stack.mount(popup, before=0 if stack.children else None)
    for old in list(stack.children)[MAX_SHOWN:]:
        old.remove()
    return popup
