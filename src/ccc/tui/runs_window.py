"""What the Goal, Review and Workflow windows share (tui.goal, tui.review,
tui.workflow): each asks the daemon to run something on a conversation
and lists its runs — a form on top, the runs in a table, the selected
one's detail under it, Start / Stop — brought up to date every 2 s with
the cursor staying on the same run."""
from __future__ import annotations

from datetime import datetime

from rich.text import Text
from textual.widgets import DataTable, Input

from ccc.i18n import _
from ccc.tui.layout import CccModal

REFRESH_SECONDS = 2.0


class RunsWindow(CccModal):
    """The window's skeleton. A subclass names its widgets by PREFIX
    ("goal": #goal-table, #goal-rounds, .goal-actions), says what its runs
    are (_runs, _find, _row) and what else follows a refresh (_after_refresh:
    its buttons, the detail)."""

    PREFIX = ""
    EMPTY = ""  # the table's only row while there are no runs (N_)

    def __init__(self, storage, queue_id: int):
        super().__init__()
        self.storage = storage
        self.queue_id = queue_id
        self._ids: list[int] = []

    # --- what a window says about its runs ---------------------------------

    def _runs(self) -> list:
        """The conversation's runs, newest first."""
        raise NotImplementedError

    def _find(self, run_id: int):
        raise NotImplementedError

    def _row(self, run, now: datetime) -> tuple:
        """The run's cells in the table."""
        raise NotImplementedError

    def _after_refresh(self) -> None:
        """The buttons and the detail, after the table was redrawn."""

    # --- the skeleton ---------------------------------------------------------

    @property
    def _table(self) -> DataTable:
        return self.query_one(f"#{self.PREFIX}-table", DataTable)

    def _open(self, *columns: str) -> None:
        """on_mount: the buttons stay out of the Tab order (the keyboard
        belongs to the form), the table gets its columns and its rows, and
        the refresh starts."""
        for button in self.query(f".{self.PREFIX}-actions Button"):
            button.can_focus = False
        self._table.add_columns(*columns)
        self._columns = len(columns)
        self._refresh()
        self.set_interval(REFRESH_SECONDS, self._refresh)

    def _refresh(self) -> None:
        table = self._table
        previous = self.selected()
        table.clear()
        runs = self._runs()
        self._ids = [run.id for run in runs]
        now = datetime.now()
        for run in runs:
            table.add_row(*self._row(run, now))
        if not runs:
            table.add_row(*[""] * (self._columns - 1), Text(_(self.EMPTY), style="dim"))
        elif previous is not None and previous.id in self._ids:
            table.move_cursor(row=self._ids.index(previous.id))
        self._after_refresh()

    def selected(self):
        """The run under the table's cursor, read again (it changes while the daemon works on it)."""
        row = self._table.cursor_row
        if row is None or row >= len(self._ids):
            return None
        return self._find(self._ids[row])

    def _rounds(self, default):
        """The number typed into the rounds field, else `default`."""
        text = self.query_one(f"#{self.PREFIX}-rounds", Input).value
        return int(text) if text.isdigit() else default

    def _started(self, message: str) -> None:
        """A run was asked for: say so and put the cursor on it (the newest is on top)."""
        self.notify(message)
        self._refresh()
        self._table.move_cursor(row=0)

    def _stopped(self, stopped: bool, message: str) -> None:
        if stopped:
            self.notify(message)
        self._refresh()

    def action_close(self) -> None:
        self.dismiss()
