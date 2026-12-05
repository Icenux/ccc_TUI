"""The Subagents view of a conversation (#286): in the place of Claude Code, a tree of what its subagents did laid
over a timeline (runs that overlap ran at once), and under it the selected run — prompt, steps, result. Read from
Claude Code's transcripts by ccc.subagent_runs, redrawn while it runs (the screen calls `refresh_runs`)."""
from __future__ import annotations

from datetime import datetime, timedelta

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.widgets import DataTable, Static

from ccc import subagent_runs
from ccc.i18n import _
from ccc.subagent_runs import Run

BAR_WIDTH = 28  # the timeline until the panel knows its width
MIN_BAR_WIDTH = 20
NAME_WIDTH = 44  # at most; a longer name ends in "…"
MIN_SPAN_MS = 10_000  # one short run still gets an axis with times
STATUS_MARK = {subagent_runs.DONE: ("✓", "green"), subagent_runs.ERROR: ("✗", "red"),
               subagent_runs.STOPPED: ("✗", "red"), subagent_runs.RUNNING: ("●", "yellow")}
TABS = ("prompt", "steps", "result")
MAIN = "\0main"  # the row of the conversation itself, the root of the tree
# The steps between the times on the axis, in seconds; the first that leaves room for its labels.
TICK_STEPS = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400)
GRID = "grey27"
EMPTY = "grey19"


def duration(ms: int) -> str:
    seconds = max(int(ms / 1000), 0)
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m{seconds:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m"


def tokens(count: int) -> str:
    return f"{count / 1000:.0f}k" if count >= 10000 else f"{count / 1000:.1f}k" if count >= 1000 else str(count)


def tree_order(runs: list[Run], collapsed: set[str], root: bool = False) -> list[tuple[Run, str]]:
    """The runs depth first, each with the lines that draw its place in the tree ("├─ ", "│  └─ "). root: the
    conversation's own runs hang from a row above them (the conversation), so they get the lines too."""
    children: dict[str, list[Run]] = {}
    known = {r.id for r in runs}
    for run in runs:
        children.setdefault(run.parent_id if run.parent_id in known else "", []).append(run)
    out: list[tuple[Run, str]] = []

    def walk(parent: str, indent: str) -> None:
        siblings = children.get(parent, [])
        drawn = bool(parent or indent or root)
        for number, run in enumerate(siblings):
            last = number == len(siblings) - 1
            out.append((run, indent + ("└─ " if last else "├─ ") if drawn else ""))
            if run.id not in collapsed:
                walk(run.id, indent + ("   " if last else "│  ") if drawn else "")

    walk("", "")
    return out


def run_end(run: Run) -> datetime | None:
    return run.started + timedelta(milliseconds=max(run.duration_ms, 0)) if run.started else None


def tick_step(window_ms: int, width: int, label: int) -> int:
    """Seconds between two times on the axis: the shortest step whose labels (`label` cells and a gap) fit."""
    for step in TICK_STEPS:
        if step * 1000 / max(window_ms, 1) * width >= label + 3:
            return step
    return TICK_STEPS[-1]


def ticks(start: datetime, window_ms: int, width: int) -> list[tuple[int, str]]:
    """The times on an axis of `width` cells from `start` over window_ms: (cell, "HH:MM" or "HH:MM:SS"), at
    round local times (every 30 s, 5 min, 1 h…)."""
    if width <= 0 or window_ms <= 0:
        return []
    seconds = tick_step(window_ms, width, 5)
    if seconds < 60:
        seconds = tick_step(window_ms, width, 8)
    fmt = "%H:%M:%S" if seconds < 60 else "%H:%M"
    local = start.astimezone()
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    since = (local - midnight).total_seconds()
    at = midnight + timedelta(seconds=-(-since // seconds) * seconds)  # the first round time from the start on
    out = []
    while (offset := (at - local).total_seconds() * 1000) <= window_ms:
        cell = int(offset / window_ms * width)
        if cell < width:
            out.append((cell, at.strftime(fmt)))
        at += timedelta(seconds=seconds)
    return out


def axis_header(marks: list[tuple[int, str]], width: int) -> Text:
    """The times over the axis, each starting at its cell; one that would run into the next or off the end is left
    out."""
    line = [" "] * width
    free = 0
    for cell, label in marks:
        if cell < free or cell + len(label) > width:
            continue
        line[cell:cell + len(label)] = label
        free = cell + len(label) + 1
    return Text("".join(line), style="bold")


def timeline(run: Run, begin: datetime, span_ms: int, window_from_ms: int = 0, width: int = BAR_WIDTH,
             grid: list[int] = (), bar: str = "█", colour: str | None = None) -> Text:
    """The run's bar on a line of `width` cells that covers span_ms from `begin` (+ window_from_ms), over the grid:
    a thin line at each cell of `grid` (the times of the axis)."""
    cells = [(" ", EMPTY)] * width
    for cell in grid:
        if 0 <= cell < width:
            cells[cell] = ("│", GRID)
    if run.started is not None and span_ms > 0:
        start = (run.started - begin).total_seconds() * 1000 - window_from_ms
        end = start + max(run.duration_ms, 1)
        if end >= 0 and start <= span_ms:
            first = max(int(start / span_ms * width), 0)
            last = min(max(int(end / span_ms * width), first), width - 1)
            colour = colour or {"done": "green", "error": "red", "stopped": "red", "running": "yellow"}.get(
                run.status, "green")
            cells[first:last + 1] = [(bar, colour)] * (last - first + 1)
    line = Text()
    for char, style in cells:
        line.append(char, style=style)
    return line


class SubagentsPanel(Vertical):
    """Closed by the screen's own Back (Esc) — see ConversationsScreen.action_back."""

    DEFAULT_CSS = """
    SubagentsPanel { width: 1fr; height: 1fr; border: round $ccc-frame; border-title-color: $ccc-title; }
    SubagentsPanel #sa-summary { height: auto; padding: 0 1; color: $text-muted; }
    SubagentsPanel #sa-table { height: 1fr; min-height: 4; }
    SubagentsPanel #sa-detail-head { height: auto; padding: 0 1; border-top: solid $ccc-frame; }
    SubagentsPanel #sa-tabs { height: 1; padding: 0 1; }
    SubagentsPanel #sa-detail { height: 1fr; min-height: 4; }
    SubagentsPanel #sa-steps { height: 1fr; min-height: 4; display: none; }
    SubagentsPanel.-steps #sa-steps { display: block; }
    SubagentsPanel.-steps #sa-detail { display: none; }
    SubagentsPanel #sa-empty { padding: 1 2; color: $text-muted; }
    """

    def __init__(self, session_id: str, name: str, runs: list[Run] | None = None):
        """runs: what the conversation's subagents did, when the caller has
        just read it (in a thread) — else it is read at mount."""
        super().__init__(id="subagents-panel")
        self.session_id = session_id
        self.conversation_name = name
        self._first_runs = runs
        self.runs: list[Run] = []
        self.rows: list[Run] = []
        self.collapsed: set[str] = set()
        self.tab = "prompt"
        self.zoom = 1
        self.selected: str | None = None
        self._drawn: object = None

    def compose(self) -> ComposeResult:
        yield Static(id="sa-summary")
        yield Static(_("This conversation has not started any subagent."), id="sa-empty")
        yield DataTable(id="sa-table", cursor_type="row", zebra_stripes=False)
        yield Static(id="sa-detail-head")
        yield Static(id="sa-tabs")
        yield VerticalScroll(Static(id="sa-body"), id="sa-detail")
        yield DataTable(id="sa-steps", cursor_type="row")

    def on_mount(self) -> None:
        self.border_title = _("{name} · Subagents").format(name=self.conversation_name)
        table = self.query_one("#sa-table", DataTable)
        steps = self.query_one("#sa-steps", DataTable)
        for label in ("#", _("AT"), _("TOOL"), _("ARGUMENT"), _("TOOK"), ""):
            steps.add_column(label)
        if self._first_runs is not None:
            self.show_runs(self._first_runs)
        else:
            self.refresh_runs()
        table.focus()

    # --- data -------------------------------------------------------------------------------

    def refresh_runs(self) -> None:
        self.show_runs(subagent_runs.read_runs(self.session_id))

    def show_runs(self, runs: list[Run]) -> None:
        """Show these runs; redraw only when something changed."""
        self.runs = runs
        key = [(r.id, r.status, r.duration_ms, len(r.steps), r.tokens) for r in self.runs]
        if key != self._drawn:
            self._drawn = key
            self._draw()

    def _span(self) -> tuple[datetime | None, int]:
        """The start of the first run and how long until the last one ended (a running one: until now)."""
        starts = [r.started for r in self.runs if r.started]
        if not starts:
            return None, 0
        begin = min(starts)
        finish = max(run_end(r) for r in self.runs if r.started)
        return begin, max(int((finish - begin).total_seconds() * 1000), 1)

    def on_resize(self, event) -> None:
        if self.runs:
            self._draw()

    @staticmethod
    def _run_name(run: Run, prefix: str, folded: bool) -> Text:
        """The tree lines, then the kind of subagent (Explore, Plan…) and what it was asked to do."""
        name = Text.assemble((prefix, "grey50"), "▸ " if folded else "", (run.kind or "?", "bold"))
        if run.description:
            name.append(" · " + run.description)
        return name

    def _bar_width(self, name_width: int) -> int:
        """What the timeline gets of the panel: all that the other columns (each with a cell of padding on
        either side, and the scrollbar) leave."""
        width = self.content_size.width
        if width <= 0:
            return BAR_WIDTH
        return max(width - (name_width + 2) - (1 + 2) - (6 + 2) - (6 + 2) - 2, MIN_BAR_WIDTH)

    def _draw(self) -> None:
        table = self.query_one("#sa-table", DataTable)
        self.query_one("#sa-empty").display = not self.runs
        table.display = bool(self.runs)
        running = sum(r.status == subagent_runs.RUNNING for r in self.runs)
        errors = sum(r.status in (subagent_runs.ERROR, subagent_runs.STOPPED) for r in self.runs)
        begin, span = self._span()
        self.query_one("#sa-summary", Static).update(Text(" · ".join([
            _("{n} runs").format(n=len(self.runs)), _("{n} running").format(n=running),
            _("{n} errors").format(n=errors), duration(span),
            _("{n} tokens").format(n=tokens(sum(r.tokens for r in self.runs if not r.parent_id))),
            *(["● " + _("live")] if running else [])])))
        keep = self.selected
        ordered = tree_order(self.runs, self.collapsed, root=True) if MAIN not in self.collapsed else []
        self.rows = [run for run, _prefix in ordered]
        names = [Text(("▸ " if MAIN in self.collapsed else "") + _("main conversation"), style="bold grey70")]
        names += [self._run_name(run, prefix, run.id in self.collapsed) for run, prefix in ordered]
        name_width = min(max(n.cell_len for n in names), NAME_WIDTH)
        for name in names:
            name.truncate(name_width, overflow="ellipsis", pad=True)
        width = self._bar_width(name_width)
        axis = max(span, MIN_SPAN_MS)
        window = axis // self.zoom if self.zoom > 1 else axis
        window_from = span - window if self.zoom > 1 and span > window else 0
        marks = ticks(begin + timedelta(milliseconds=window_from), window, width) if begin else []
        grid = [cell for cell, _label in marks]
        table.clear(columns=True)
        table.add_column(_("SUBAGENT"), key="name")
        table.add_column(axis_header(marks, width), key="axis")
        table.add_column("", key="mark")
        table.add_column(Text(_("TIME"), justify="right"), key="time", width=6)
        table.add_column(Text(_("TOKENS"), justify="right"), key="tokens", width=6)
        if begin:
            main = Run(id=MAIN, parent_id="", kind="", description="", started=begin, duration_ms=span,
                       status=subagent_runs.RUNNING if running else subagent_runs.DONE)
            table.add_row(names[0], timeline(main, begin, window, window_from, width, grid, "━", "grey50"),
                          Text("●", style="yellow") if running else "", Text(duration(span), justify="right"),
                          Text("–", justify="right"), key=MAIN)
        for run, name in zip(self.rows, names[1:]):
            mark, colour = STATUS_MARK.get(run.status, ("?", "white"))
            table.add_row(
                name, timeline(run, begin, window, window_from, width, grid) if begin else "",
                Text(mark, style=colour), Text(duration(run.duration_ms), justify="right"),
                Text(tokens(run.tokens), justify="right"), key=run.id)
        if table.row_count:
            keys = ([MAIN] if begin else []) + [r.id for r in self.rows]
            index = keys.index(keep) if keep in keys else min(1, len(keys) - 1)  # the first subagent, not the root
            table.move_cursor(row=index)
            self.selected = keys[index]
        self._draw_detail()

    def selected_run(self) -> Run | None:
        return next((r for r in self.runs if r.id == self.selected), None)

    def _draw_detail(self) -> None:
        run = self.selected_run()
        head = self.query_one("#sa-detail-head", Static)
        if run is None:
            head.update(Text(_("main conversation"), style="bold") if self.selected == MAIN else "")
            self.query_one("#sa-tabs", Static).update("")
            self.set_class(False, "-steps")
            self.query_one("#sa-body", Static).update(
                Text(_("Choose a subagent to see what it was asked, its steps and its result."), style="grey62")
                if self.selected == MAIN else "")
            return
        mark, colour = STATUS_MARK.get(run.status, ("?", "white"))
        parent = next((r for r in self.runs if r.id == run.parent_id), None)
        head.update(Text.assemble(
            (run.description or run.kind, "bold"), "  ", (f"{mark} {_(run.status)}", colour), "\n",
            (_("by {who} · started {at} · took {took} · {model} · {tools} tools · {tokens} tokens").format(
                who=(parent.description or parent.kind) if parent else _("the conversation"),
                at=run.started.astimezone().strftime("%H:%M:%S") if run.started else "–", took=duration(run.duration_ms),
                model=run.model or "–", tools=run.tool_count, tokens=tokens(run.tokens)), "grey62")))
        self.query_one("#sa-tabs", Static).update(Text("   ").join(
            Text(label, style="bold reverse" if key == self.tab else "grey62")
            for key, label in (("prompt", _("Prompt")), ("steps", _("Steps")), ("result", _("Result")))))
        self.set_class(self.tab == "steps", "-steps")
        body = self.query_one("#sa-body", Static)
        if self.tab == "prompt":
            body.update(Text(run.prompt or "–"))
        elif self.tab == "result":
            body.update(Text(run.result or _("(no result yet)")))
        else:
            steps = self.query_one("#sa-steps", DataTable)
            steps.clear()
            for step in run.steps:
                steps.add_row(
                    str(step.index + 1), f"+{duration(step.offset_ms)}", Text(step.tool, style="yellow" if step.agent_id else ""),
                    Text(step.arg), "…" if step.duration_ms is None else duration(step.duration_ms),
                    Text(("→ " + step.agent_id[:8]) if step.agent_id else ("✗ " + step.error if step.error else ""),
                         style="red" if step.error else "yellow"), key=str(step.index))

    # --- keys -------------------------------------------------------------------------------

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id == "sa-table" and event.row_key is not None and event.row_key.value != self.selected:
            self.selected = event.row_key.value
            self._draw_detail()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Enter on a step that started a nested subagent: go to that run."""
        if event.data_table.id != "sa-steps":
            return
        run = self.selected_run()
        step = run.steps[int(event.row_key.value)] if run and event.row_key.value is not None else None
        if step and step.agent_id in {r.id for r in self.runs}:
            self.tab = "prompt"
            self.selected = step.agent_id
            table = self.query_one("#sa-table", DataTable)
            if step.agent_id in {r.id for r in self.rows}:
                # By its key: row 0 is the conversation itself, so self.rows is one off.
                table.move_cursor(row=table.get_row_index(step.agent_id))
            self._draw_detail()
            table.focus()

    # The view's own keys (arrows, Tab, + and −) are fixed; b and Esc are the screen's (Subagents, Back).
    KEYS = {"left": "action_fold", "right": "action_unfold", "tab": "action_next_tab", "plus": "action_zoom_in",
            "equals_sign": "action_zoom_in", "minus": "action_zoom_out"}

    def on_key(self, event) -> None:
        action = self.KEYS.get(event.key)
        if action is not None:
            event.stop()
            event.prevent_default()
            getattr(self, action)()

    def action_fold(self) -> None:
        if self.selected == MAIN or self.selected and any(r.parent_id == self.selected for r in self.runs):
            self.collapsed.add(self.selected)
            self._draw()  # the runs are in memory: folding reads no transcript

    def action_unfold(self) -> None:
        if self.selected in self.collapsed:
            self.collapsed.discard(self.selected)
            self._draw()

    def action_next_tab(self) -> None:
        self.tab = TABS[(TABS.index(self.tab) + 1) % len(TABS)]
        self._draw_detail()
        (self.query_one("#sa-steps") if self.tab == "steps" else self.query_one("#sa-table")).focus()

    def action_zoom_in(self) -> None:
        self.zoom = min(self.zoom * 2, 16)
        self._draw()

    def action_zoom_out(self) -> None:
        self.zoom = max(self.zoom // 2, 1)
        self._draw()
