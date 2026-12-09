"""The Workflow view (W; #222, ccc.pipelines): your automations. On top the
workflows (on/off, triggers, next and last run), in the middle the selected
one's graph — each node a box, coloured by how it went in the run selected
below — and at the bottom its runs. Enter on a run shows what each node got
and gave back; from there a run starts again from any node.

+ new, e edit (a form), E edit as JSON, r run (asks for its inputs), x stop
the run, Space schedule on/off, Del delete, i import, o export."""
from __future__ import annotations

import json
from pathlib import Path

from rich.columns import Columns
from rich.console import Group
from rich.panel import Panel
from rich.text import Text
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Static

from ccc import external_editor, keymap, pipelines
from ccc.export_paths import export_folder, home_short
from ccc.i18n import _
from ccc.models import PipelineRun, PipelineStatus
from ccc.tui import theme
from ccc.tui.layout import MODAL_CSS, CccModal, ConfirmModal, SidebarButton, SidebarScreen

REFRESH_SECONDS = 1.0

STATE_STYLES = {"done": "green", "reused": "green", "running": "yellow", "error": "red", "skipped": "grey50",
                "pending": "grey50", "waiting": "magenta", "approved": "green", "rejected": "red"}
STATE_ICONS = {"done": "✓", "reused": "↺", "running": "▶", "error": "✗", "skipped": "–", "pending": "○",
               "waiting": "⏸", "approved": "✓", "rejected": "✗"}
RUN_STYLES = {PipelineStatus.QUEUED: "grey62", PipelineStatus.RUNNING: "bold yellow",
              PipelineStatus.SUCCEEDED: "bold green", PipelineStatus.FAILED: "bold red",
              PipelineStatus.STOPPING: "yellow", PipelineStatus.STOPPED: "grey62"}

NEW_BUTTON = SidebarButton("sidebar-workflow-new", _("New workflow ({key})"), "green", "add", "workflows.add")
RUN_BUTTON = SidebarButton("sidebar-workflow-run", _("Run ({key})"), "blue", "run", "workflows.run")
EDIT_BUTTON = SidebarButton("sidebar-workflow-edit", _("Edit ({key})"), "teal", "edit", "workflows.edit")
AI_BUTTON = SidebarButton("sidebar-workflow-ai", _("With Claude ({key})"), "warning", "ai", "workflows.ai")
IMPORT_BUTTON = SidebarButton("sidebar-workflow-import", _("Import ({key})"), "teal", "import_workflow",
                              "workflows.import")
INSTALL_BUTTON = SidebarButton("sidebar-workflow-install", _("Install from git… ({key})"), "teal", "install_git",
                               "workflows.install")


def layers(definition: dict) -> list[list[str]]:
    """The nodes by depth: a node is one row below the deepest node it waits for."""
    nodes = {n["id"]: n for n in definition["nodes"]}
    depth: dict[str, int] = {}

    def of(node_id: str) -> int:
        if node_id not in depth:
            after = [pipelines._split_ref(r)[0] for r in nodes[node_id]["after"]]
            depth[node_id] = 1 + max((of(a) for a in after), default=-1)
        return depth[node_id]

    rows: list[list[str]] = []
    for node in definition["nodes"]:
        level = of(node["id"])
        while len(rows) <= level:
            rows.append([])
        rows[level].append(node["id"])
    return rows


def node_states(storage, run: PipelineRun | None) -> dict[str, str]:
    """node → how its last attempt in the run went ("pending" when it hasn't started)."""
    if run is None:
        return {}
    return {node.node: node.status for node in storage.node_runs(run.id)}


def graph(definition: dict, states: dict[str, str] | None = None):
    """The workflow as boxes, row by row (what runs in parallel side by side), each with its type, what it
    waits for and — for a run — an icon and colour of how it went."""
    states = states or {}
    nodes = {n["id"]: n for n in definition["nodes"]}
    parts = []
    for i, row in enumerate(layers(definition)):
        if i:
            parts.append(Text("  ↓", style=theme.TEXT_MUTED))
        boxes = []
        for node_id in row:
            node = nodes[node_id]
            state = states.get(node_id, "pending")
            body = Text(_(pipelines.KIND_LABELS[node["type"]]), style="bold")
            if node.get("title"):
                body.append(f"  {node['title']}", style=theme.TEXT_MUTED)
            if node["after"]:
                body.append("\n← " + ", ".join(node["after"]), style=theme.TEXT_MUTED)
            boxes.append(Panel(body, title=f"{STATE_ICONS[state]} {node_id}", title_align="left",
                               border_style=STATE_STYLES[state], expand=False))
        parts.append(Columns(boxes, padding=(0, 1)))
    return Group(*parts)


def run_note(run: PipelineRun) -> str:
    if run.error:
        return run.error.splitlines()[0]
    if run.resume.get("from"):
        return _("again from {node} (run {run})").format(node=run.resume["from"], run=run.resume.get("run", "?"))
    return ""


class WorkflowsScreen(SidebarScreen):
    VIEW = "workflows"

    BINDINGS = [
        keymap.binding("screen.back", "back", _("Back"), show=False),
        keymap.binding("workflows.add", "add", _("New")),
        keymap.binding("workflows.ai", "ai", _("With Claude")),
        keymap.binding("workflows.edit", "edit", _("Edit")),
        keymap.binding("workflows.edit_json", "edit_json", _("JSON"), show=False),
        keymap.binding("workflows.run", "run", _("Run")),
        keymap.binding("workflows.stop", "stop", _("Stop"), show=False),
        keymap.binding("workflows.toggle", "toggle", _("Schedule on/off"), show=False),
        keymap.binding("workflows.delete", "delete", _("Delete"), show=False),
        keymap.binding("workflows.import", "import_workflow", _("Import")),
        keymap.binding("workflows.export", "export", _("Export"), show=False),
        keymap.binding("workflows.install", "install_git", _("From git"), show=False),
        keymap.binding("workflows.update", "update_git", _("Update"), show=False),
        keymap.binding("workflows.webhook", "webhook", _("Webhook"), show=False),
    ]

    DEFAULT_CSS = """
    WorkflowsScreen #main {
        padding: 0 1;
    }
    WorkflowsScreen .workflows-head {
        height: 2;
        padding: 1 0 0 0;
        color: $ccc-text-muted;
        text-style: bold;
    }
    WorkflowsScreen #workflows-table {
        height: auto;
        max-height: 30%;
        background: transparent;
    }
    WorkflowsScreen #workflows-graph-box {
        height: 1fr;
        border-top: solid $ccc-line;
    }
    WorkflowsScreen #workflows-runs {
        height: auto;
        max-height: 25%;
        background: transparent;
    }
    WorkflowsScreen DataTable > .datatable--cursor {
        background: $ccc-selection;
        color: $ccc-accent;
        text-style: bold;
    }
    WorkflowsScreen #workflows-foot {
        height: auto;
        color: $ccc-text-muted;
    }
    """

    def __init__(self, storage, select: str | None = None):
        super().__init__(storage)
        self._names: list[str] = []
        self._runs: list[PipelineRun] = []
        self._signature = None
        self._select = select

    def sidebar_buttons(self) -> list[SidebarButton]:
        return [NEW_BUTTON, AI_BUTTON, RUN_BUTTON, EDIT_BUTTON, IMPORT_BUTTON, INSTALL_BUTTON]

    def compose_main(self):
        yield Static(id="workflows-head", classes="workflows-head")
        yield DataTable(id="workflows-table", cursor_type="row", zebra_stripes=False)
        yield VerticalScroll(Static(id="workflows-graph"), id="workflows-graph-box")
        yield Static(id="workflows-runs-head", classes="workflows-head")
        yield DataTable(id="workflows-runs", cursor_type="row", zebra_stripes=False)
        yield Static(id="workflows-foot")

    def on_mount(self) -> None:
        table = self.query_one("#workflows-table", DataTable)
        for title in (_("WORKFLOW"), _("SCHEDULE"), _("TRIGGERS"), _("NEXT"), _("LAST RUN")):
            table.add_column(title)
        runs = self.query_one("#workflows-runs", DataTable)
        for title in (_("RUN"), _("STARTED"), _("TRIGGER"), _("STATE"), _("NOTE")):
            runs.add_column(title)
        self.refresh_page(select=self._select)
        table.focus()
        self.set_interval(REFRESH_SECONDS, self.refresh_page)

    # --- what's shown --------------------------------------------------------------------------

    def selected_name(self) -> str | None:
        table = self.query_one("#workflows-table", DataTable)
        if not self._names or not 0 <= table.cursor_row < len(self._names):
            return None
        return self._names[table.cursor_row]

    def selected_run(self) -> PipelineRun | None:
        table = self.query_one("#workflows-runs", DataTable)
        if not self._runs or not 0 <= table.cursor_row < len(self._runs):
            return None
        return self._runs[table.cursor_row]

    def refresh_page(self, select: str | None = None) -> None:
        if self.app.screen is not self and select is None:
            return
        pipelines_found = self.storage.list_pipelines()
        last = {p.name: (self.storage.list_pipeline_runs(p.name, limit=1) or [None])[0] for p in pipelines_found}
        table = self.query_one("#workflows-table", DataTable)
        keep = select or self.selected_name()
        rows = []
        for p in pipelines_found:
            schedule = (_("on") if p.enabled else _("off")) if pipelines.watches(p.definition) else "—"
            when = f"{p.next_run_at:%Y-%m-%d %H:%M}" if p.next_run_at and p.enabled else "—"
            run = last[p.name]
            rows.append((p.name, pipelines.title(p.definition), schedule, self._triggers(p.definition), when,
                         run.status if run else None))
        if rows != self._signature or select is not None:
            self._signature = rows
            row_before = table.cursor_row
            table.clear()
            self._names = [r[0] for r in rows]
            for name, title, schedule, triggers, when, status in rows:
                label = Text(title) if title == name else Text.assemble(title, (f"  {name}", theme.TEXT_MUTED))
                table.add_row(label, schedule, triggers, when,
                              Text(_(pipelines.STATUS_LABELS[status]), style=RUN_STYLES[status]) if status else "—",
                              key=name)
            if keep in self._names:
                table.move_cursor(row=self._names.index(keep))
            elif self._names:
                table.move_cursor(row=min(row_before, len(self._names) - 1))
        self.query_one("#workflows-head", Static).update(Text.assemble(
            (_("WORKFLOW"), "bold"), "   ", (_("{n} workflows").format(n=len(rows)), theme.TEXT_MUTED)))
        self._show_runs()
        self._show_foot()

    @staticmethod
    def _triggers(definition: dict) -> str:
        return ", ".join(t["cron"] if t["type"] == "schedule" else pipelines.trigger_text(t)
                         for t in definition["triggers"]) or "—"

    def _show_runs(self) -> None:
        name = self.selected_name()
        runs = self.storage.list_pipeline_runs(name, limit=50) if name else []
        table = self.query_one("#workflows-runs", DataTable)
        signature = [(r.id, r.status, r.error) for r in runs]
        if signature != [(r.id, r.status, r.error) for r in self._runs] or not table.row_count and runs:
            keep = self.selected_run().id if self.selected_run() else None
            table.clear()
            self._runs = runs
            for r in runs:
                table.add_row(str(r.id), f"{r.created_at:%Y-%m-%d %H:%M:%S}",
                              _(pipelines.TRIGGER_LABELS.get(r.trigger, r.trigger)),
                              Text(_(pipelines.STATUS_LABELS[r.status]), style=RUN_STYLES[r.status]),
                              Text(run_note(r)[:80], style=theme.TEXT_MUTED), key=str(r.id))
            ids = [r.id for r in runs]
            if keep in ids:
                table.move_cursor(row=ids.index(keep))
        else:
            self._runs = runs
        self.query_one("#workflows-runs-head", Static).update(Text.assemble(
            (_("RUNS"), "bold"), "   ", (name or "", theme.TEXT_MUTED)))
        self._show_graph()

    def _show_graph(self) -> None:
        name = self.selected_name()
        box = self.query_one("#workflows-graph", Static)
        if name is None:
            keys = keymap.current(self.storage)
            box.update(Text(_("No workflows yet — {add} makes one, {imp} imports a file.").format(
                add=keymap.pretty(keys["workflows.add"]), imp=keymap.pretty(keys["workflows.import"])),
                style=theme.TEXT_MUTED))
            return
        pipeline = self.storage.find_pipeline(name)
        if pipeline is None:
            return
        runs_focused = self.app.focused is self.query_one("#workflows-runs", DataTable)
        run = self.selected_run() if runs_focused else (self._runs[0] if self._runs else None)
        definition = run.definition if run is not None and runs_focused else pipeline.definition
        head = Text.assemble((pipelines.title(definition), "bold"), "  ")
        if definition.get("description"):
            head.append(definition["description"], style=theme.TEXT_MUTED)
        if run is not None:
            head.append("   " + _("run {id}: ").format(id=run.id), style=theme.TEXT_MUTED)
            head.append(_(pipelines.STATUS_LABELS[run.status]), style=RUN_STYLES[run.status])
        from ccc import pipeline_install

        origin = pipeline_install.origin_text(self.storage.pipeline_origin(name))
        if origin:
            head.append("\n" + _("Installed from {origin}").format(origin=origin), style=theme.TEXT_MUTED)
        try:
            drawing = graph(definition, node_states(self.storage, run))
        except (KeyError, ValueError):
            drawing = Text(pipelines.describe(definition))
        box.update(Group(head, Text(""), drawing))

    def _show_foot(self) -> None:
        keys = keymap.current(self.storage)
        parts = [("↵", _("runs / detail")), (keys["workflows.run"], _("run")), (keys["workflows.edit"], _("edit")),
                 (keys["workflows.toggle"], _("schedule")), (keys["workflows.stop"], _("stop"))]
        text = Text(style=theme.TEXT_MUTED)
        for key, label in parts:
            text.append(keymap.pretty(key) if key != "↵" else key, style="bold")
            text.append(f" {label}     ")
        self.query_one("#workflows-foot", Static).update(text)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id == "workflows-table":
            self._runs = []
            self._show_runs()
        else:
            self._show_graph()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "workflows-table":
            self.query_one("#workflows-runs", DataTable).focus()
            self._show_graph()
        elif self.selected_run() is not None:
            self.app.push_screen(RunModal(self.storage, self.selected_run().id))

    def on_descendant_focus(self, event) -> None:
        if getattr(event, "widget", None) is not None and getattr(event.widget, "id", "") in (
                "workflows-runs", "workflows-table"):
            self._show_graph()

    def action_back(self) -> None:
        runs = self.query_one("#workflows-runs", DataTable)
        if self.app.focused is runs:
            self.query_one("#workflows-table", DataTable).focus()
            self._show_graph()
            return
        super().action_back()

    # --- actions -------------------------------------------------------------------------------

    def _pipeline(self):
        name = self.selected_name()
        return self.storage.find_pipeline(name) if name else None

    def action_add(self) -> None:
        from ccc.tui.workflow_edit import WorkflowEditModal

        self.app.push_screen(WorkflowEditModal(self.storage, None), self._saved)

    def action_ai(self) -> None:
        from ccc.tui.workflow_ai import BuilderModal

        pipeline = self._pipeline()
        self.app.push_screen(BuilderModal(self.storage, pipeline.definition if pipeline else None), self._saved)

    def action_edit(self) -> None:
        from ccc.tui.workflow_edit import WorkflowEditModal

        pipeline = self._pipeline()
        if pipeline is not None:
            self.app.push_screen(WorkflowEditModal(self.storage, pipeline.definition), self._saved)

    def _saved(self, name: str | None) -> None:
        if name:
            self.refresh_page(select=name)

    def action_edit_json(self, text: str | None = None, original: str | None = None) -> None:
        pipeline = self._pipeline()
        if pipeline is None and text is None:
            return
        original = original or pipeline.name
        argv = external_editor.command(self.storage)
        if argv is None:
            self.notify(_("No editor found — install one (e.g. nano) or set $EDITOR."), severity="warning")
            return
        start = text if text is not None else json.dumps(pipeline.definition, ensure_ascii=False, indent=2) + "\n"
        try:
            with self.app.suspend():
                edited = external_editor.edit(argv, start, Path(self.storage.db_path).parent / "workflows-edit")
        except Exception as exc:  # SuspendNotSupported (textual serve), the editor failing to start
            self.notify(_("Can't open the editor here ({error}).").format(error=type(exc).__name__), severity="error")
            return
        if edited is None:
            return
        try:
            definition = json.loads(edited)
            saved = save_replacing(self.storage, definition, original)
        except ValueError as exc:
            def again(yes: bool | None) -> None:
                if yes:
                    self.action_edit_json(edited, original)

            self.app.push_screen(ConfirmModal(_("Workflow not saved"), _("{error}\n\nEdit it again?").format(
                error=exc)), again)
            return
        self.notify(_("Workflow “{name}” saved.").format(name=saved))
        self.refresh_page(select=saved)

    def action_run(self) -> None:
        pipeline = self._pipeline()
        if pipeline is None:
            return
        if pipeline.definition["inputs"]:
            self.app.push_screen(RunInputsModal(pipeline.definition), lambda values: self._start(pipeline.name, values))
        else:
            self._start(pipeline.name, {})

    def _start(self, name: str, values: dict | None) -> None:
        if values is None:
            return
        try:
            run = pipelines.start(self.storage, name, values)
        except ValueError as exc:
            self.notify(str(exc), severity="error")
            return
        self.notify(_("Run {id} queued — the daemon starts it.").format(id=run.id))
        self.refresh_page(select=name)

    def action_stop(self) -> None:
        run = self.selected_run() if self._runs else None
        if run is None or run.status in pipelines.FINISHED:
            run = next((r for r in self._runs if r.status not in pipelines.FINISHED), None)
        if run is None:
            self.notify(_("Nothing runs."), severity="warning")
            return
        pipelines.stop(self.storage, run.id)
        self.notify(_("Run {id} stops.").format(id=run.id))
        self.refresh_page(select=self.selected_name())

    def action_toggle(self) -> None:
        pipeline = self._pipeline()
        if pipeline is None:
            return
        if not pipelines.watches(pipeline.definition):
            self.notify(_("Nothing starts the workflow on its own — add a schedule or an event in the editor (e)."),
                        severity="warning")
            return
        pipelines.set_enabled(self.storage, pipeline.name, not pipeline.enabled)
        self.notify(_("Its schedule is off.") if pipeline.enabled else _("Its schedule is on."))
        self.refresh_page(select=pipeline.name)

    def action_delete(self) -> None:
        pipeline = self._pipeline()
        if pipeline is None:
            return

        def answered(yes: bool | None) -> None:
            if yes:
                self.storage.delete_pipeline(pipeline.name)
                self.refresh_page(select="")

        self.app.push_screen(ConfirmModal(_("Delete workflow"), _(
            "Delete the workflow “{name}”? Its runs stay in the history; without an exported file it can't be "
            "brought back.").format(name=pipeline.name)), answered)

    def action_import_workflow(self) -> None:
        self.app.push_screen(ImportModal(self.storage), self._saved)

    def action_install_git(self) -> None:
        self.app.push_screen(InstallModal(self.storage), self._saved)

    def action_update_git(self) -> None:
        from ccc import pipeline_install

        pipeline = self._pipeline()
        if pipeline is None:
            return
        if self.storage.pipeline_origin(pipeline.name) is None:
            self.notify(_("“{name}” wasn't installed from git (ccc workflow install).").format(name=pipeline.name),
                        severity="warning")
            return
        self.notify(_("Fetching {name}'s repository…").format(name=pipeline.name))
        self.run_worker(lambda: self._fetch_update(pipeline.name), thread=True, exclusive=True, group="install")

    def _fetch_update(self, name: str) -> None:
        from ccc import pipeline_install

        try:
            update = pipeline_install.check_update(self.storage, name)
        except ValueError as exc:
            self.app.call_from_thread(self.notify, str(exc), severity="error")
            return
        self.app.call_from_thread(self._offer_update, update)

    def _offer_update(self, update) -> None:
        from ccc import pipeline_install

        if update.definition is None:
            self.notify(update.error, severity="error")
            return
        if not update.diff:
            if update.source.commit != update.origin["commit"]:
                pipeline_install.apply_update(self.storage, update)
            self.notify(_("“{name}” is up to date ({commit}).").format(name=update.name,
                                                                       commit=update.source.commit[:12]))
            return
        missing = pipeline_install.missing_secrets(update.definition)
        text = update.diff + ("\n\n" + _("It needs secrets you haven't set: {names} — ccc workflow secrets set "
                                          "NAME.").format(names=", ".join(missing)) if missing else "")

        def answered(yes: bool | None) -> None:
            if yes:
                pipeline_install.apply_update(self.storage, update)
                self._saved(update.name)

        self.app.push_screen(ConfirmModal(_("Update {name}").format(name=update.name),
                                          text + "\n\n" + _("Take this change?")), answered)

    def action_webhook(self) -> None:
        from ccc import api, pipeline_events

        pipeline = self._pipeline()
        if pipeline is None:
            return
        if not any(t["type"] == "webhook" for t in pipeline.definition["triggers"]):
            self.notify(_("The workflow has no webhook trigger — add it in the editor (e)."), severity="warning")
            return

        def make(yes: bool | None) -> None:
            if not yes:
                return
            token = pipeline_events.new_webhook_token(self.storage, pipeline.name)
            self.app.push_screen(ConfirmModal(_("Webhook of {name}").format(name=pipeline.name), _(
                "Address: POST http://127.0.0.1:{port}/api/v1/hooks/{name}\nToken (shown only now): {token}\n\n"
                "Send it as the X-CCC-Token header or ?token=…; the body is {{{{event.body}}}} in the workflow.").format(
                port=api.DEFAULT_PORT, name=pipeline.name, token=token), can_confirm=False))

        question = _("Make a new token for the webhook of “{name}”?").format(name=pipeline.name)
        if pipeline_events.has_webhook_token(self.storage, pipeline.name):
            question += "\n" + _("The old token stops working.")
        self.app.push_screen(ConfirmModal(_("Webhook"), question), make)

    def action_export(self) -> None:
        pipeline = self._pipeline()
        if pipeline is None:
            return
        try:
            path = pipelines.export(self.storage, pipeline.name, export_folder(self.storage))
        except (OSError, ValueError) as exc:
            self.notify(str(exc), severity="error")
            return
        self.notify(_("Exported to {path}").format(path=home_short(path)))


def save_replacing(storage, definition, original: str | None) -> str:
    """Save an edited workflow. Renamed: under the new name (never over another workflow), and the old one goes."""
    clean = pipelines.validate(definition)
    name = clean["name"]
    if name != original and storage.find_pipeline(name) is not None:
        raise ValueError(_("You have a workflow “{name}” already.").format(name=name))
    old = storage.find_pipeline(original) if original else None
    pipelines.save(storage, clean)
    if old is not None and name != original:
        storage.delete_pipeline(original)
        if not old.enabled:
            pipelines.set_enabled(storage, name, False)
    return name


class RunInputsModal(CccModal):
    """The values of a workflow's inputs for one run (prefilled with the defaults). Dismisses {name: value}."""

    DEFAULT_CSS = MODAL_CSS.format(cls="RunInputsModal")
    BINDINGS = [keymap.binding("window.cancel", "cancel", _("Cancel"))]

    def __init__(self, definition: dict):
        super().__init__()
        self.definition = definition

    def compose(self):
        fields = []
        for name, spec in self.definition["inputs"].items():
            label = name + (f" — {spec['description']}" if spec.get("description") else "")
            fields += [Static(label, classes="modal-label"), Input(spec["default"], id=f"input-{name}")]
        box = Container(
            *fields,
            Horizontal(Button(_("Cancel"), id="inputs-cancel", classes="modal-cancel"),
                       Button(_("Run"), id="inputs-run", classes="modal-submit"), classes="modal-buttons"),
        )
        box.border_title = _("Run {name}").format(name=pipelines.title(self.definition))
        yield box

    def on_mount(self) -> None:
        inputs = list(self.query(Input))
        if inputs:
            inputs[0].focus()

    def _values(self) -> dict[str, str]:
        return {name: self.query_one(f"#input-{name}", Input).value for name in self.definition["inputs"]}

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(self._values())

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(self._values() if event.button.id == "inputs-run" else None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ImportModal(CccModal):
    """A workflow file to import: everything it does is shown first, saved only when confirmed."""

    DEFAULT_CSS = MODAL_CSS.format(cls="ImportModal")
    BINDINGS = [keymap.binding("window.cancel", "cancel", _("Cancel"))]

    def __init__(self, storage):
        super().__init__()
        self.storage = storage

    def compose(self):
        box = Container(
            Static(_("File (NAME.ccc-workflow.json)"), classes="modal-label"),
            Input(home_short(export_folder(self.storage)) + "/", id="import-path"),
            Static("", id="import-error", classes="modal-error"),
        )
        box.border_title = _("Import a workflow")
        yield box

    def on_mount(self) -> None:
        self.query_one("#import-path", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        try:
            definition = pipelines.read_definition(event.value.strip())
        except ValueError as exc:
            self.query_one("#import-error", Static).update(Text(str(exc)))
            return
        exists = self.storage.find_pipeline(definition["name"]) is not None
        question = _("Save this workflow? It runs commands on this machine, connects to the addresses in it and "
                     "tells AI what to do, with full permissions.")
        if exists:
            question += "\n" + _("It replaces your workflow “{name}”.").format(name=definition["name"])

        def answered(yes: bool | None) -> None:
            if yes:
                pipelines.save(self.storage, definition)
                self.dismiss(definition["name"])

        self.app.push_screen(ConfirmModal(_("Import a workflow"),
                                          pipelines.details(definition) + "\n\n" + question), answered)

    def action_cancel(self) -> None:
        self.dismiss(None)


class InstallModal(CccModal):
    """Workflows from a git repository (pipeline_install): fetched, everything they do shown, installed — off —
    only when confirmed."""

    DEFAULT_CSS = MODAL_CSS.format(cls="InstallModal")
    BINDINGS = [keymap.binding("window.cancel", "cancel", _("Cancel"))]

    def __init__(self, storage):
        super().__init__()
        self.storage = storage

    def compose(self):
        box = Container(
            Static(_("Git repository (URL, #branch, tag or commit)"), classes="modal-label"),
            Input(placeholder="https://git.example.ts.net/nekdo/proj#main", id="install-url"),
            Static(_("Folder in it (empty: its top folder and workflows/)"), classes="modal-label"),
            Input(id="install-path"),
            Static("", id="install-error", classes="modal-error"),
        )
        box.border_title = _("Install workflows from git")
        yield box

    def on_mount(self) -> None:
        self.query_one("#install-url", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        from ccc import pipeline_install  # Enter in either field fetches (the folder is optional)

        try:
            url, ref = pipeline_install.split_source(self.query_one("#install-url", Input).value)
        except ValueError as exc:
            self.query_one("#install-error", Static).update(Text(str(exc)))
            return
        path = self.query_one("#install-path", Input).value.strip()
        self.query_one("#install-error", Static).update(Text(_("Fetching {url}…").format(url=url)))
        self.run_worker(lambda: self._fetch(url, ref, path), thread=True, exclusive=True, group="install")

    def _fetch(self, url: str, ref: str, path: str) -> None:
        from ccc import pipeline_install

        try:
            source = pipeline_install.fetch(url, ref, path)
        except ValueError as exc:
            self.app.call_from_thread(self.query_one("#install-error", Static).update, Text(str(exc)))
            return
        self.app.call_from_thread(self._offer, source)

    def _offer(self, source) -> None:
        from ccc import pipeline_install

        found = pipeline_install.workflows(source)
        if not found:
            self.query_one("#install-error", Static).update(Text(_(
                "No workflow in {url} — a repository keeps them as JSON files in its top folder or in workflows/ "
                "(or say which folder).").format(url=source.url)))
            return
        self.query_one("#install-error", Static).update("")
        question = _("Install {n} workflow(s), off? They run commands on this machine, connect to the addresses in "
                     "them and tell AI what to do, with full permissions.").format(n=len(found))
        taken = pipeline_install.conflicts(self.storage, source)
        if taken:
            question += "\n" + _("They replace your workflows {names}.").format(names=", ".join(taken))

        def answered(yes: bool | None) -> None:
            if yes:
                names = pipeline_install.install(self.storage, source)
                missing = sorted({m for one in found for m in pipeline_install.missing_secrets(one.definition)})
                if missing:
                    self.notify(_("They need secrets you haven't set: {names} — ccc workflow secrets set NAME.")
                                .format(names=", ".join(missing)), severity="warning", timeout=15)
                self.dismiss(names[0])

        self.app.push_screen(ConfirmModal(_("Install workflows from git"),
                                          pipeline_install.describe_source(source) + "\n\n" + question), answered)

    def action_cancel(self) -> None:
        self.dismiss(None)


class RunModal(CccModal):
    """One run: its nodes (each attempt), what the highlighted one got, gave back or why it failed; start the
    run again from that node, or stop it."""

    DEFAULT_CSS = MODAL_CSS.format(cls="RunModal") + """
    RunModal > Container {
        width: 90%;
        height: 90%;
    }
    RunModal #run-nodes {
        height: 35%;
    }
    RunModal #run-detail-box {
        height: 1fr;
        border-top: solid $ccc-line;
    }
    RunModal .modal-buttons {
        height: 3;
    }
    RunModal .modal-buttons Button {
        margin-left: 1;
    }
    """
    BINDINGS = [
        keymap.binding("window.cancel", "cancel", _("Close")),
        keymap.binding("workflow_run.rerun", "rerun", _("Again from here")),
        keymap.binding("workflow_run.explain", "explain", _("Why it failed")),
        keymap.binding("workflow_run.approve", "answer(True)", _("Approve")),
        keymap.binding("workflow_run.reject", "answer(False)", _("Reject")),
        keymap.binding("workflow_run.stop", "stop", _("Stop")),
    ]

    def __init__(self, storage, run_id: int):
        super().__init__()
        self.storage = storage
        self.run_id = run_id
        self._rows: list = []

    def compose(self):
        box = Container(
            Static(id="run-head"),
            DataTable(id="run-nodes", cursor_type="row", zebra_stripes=False),
            VerticalScroll(Static(id="run-detail"), id="run-detail-box"),
            Horizontal(Button(_("Close"), id="run-close", classes="modal-cancel"),
                       Button(_("Approve"), id="run-approve", classes="modal-submit"),
                       Button(_("Reject"), id="run-reject", classes="modal-cancel"),
                       Button(_("Stop"), id="run-stop", classes="modal-cancel"),
                       Button(_("Why it failed (Claude)"), id="run-explain", classes="modal-cancel"),
                       Button(_("Again from this node"), id="run-rerun", classes="modal-submit"),
                       classes="modal-buttons"),
        )
        box.border_title = _("Run {id}").format(id=self.run_id)
        yield box

    def on_mount(self) -> None:
        table = self.query_one("#run-nodes", DataTable)
        for title in (_("NODE"), _("TYPE"), _("ATTEMPT"), _("STATE"), _("TOOK")):
            table.add_column(title)
        self._refresh()
        table.focus()
        self.set_interval(REFRESH_SECONDS, self._refresh)

    def _run(self) -> PipelineRun | None:
        return self.storage.find_pipeline_run(self.run_id)

    def _refresh(self) -> None:
        run = self._run()
        if run is None:
            return
        head = Text.assemble((f"{pipelines.title(run.definition)}  ", "bold"),
                             (_(pipelines.STATUS_LABELS[run.status]), RUN_STYLES[run.status]),
                             (f"  ·  {run.created_at:%Y-%m-%d %H:%M:%S}", theme.TEXT_MUTED))
        if run.input:
            head.append("\n" + _("Input: {values}").format(values=", ".join(f"{k}={v}" for k, v in run.input.items())),
                        style=theme.TEXT_MUTED)
        if run.event:
            head.append("\n" + _("Started by: {event}").format(
                event=json.dumps(run.event, ensure_ascii=False)[:200]), style=theme.TEXT_MUTED)
        if run.error:
            head.append("\n" + run.error, style="red")
        self.query_one("#run-head", Static).update(head)
        rows = self.storage.node_runs(run.id)
        if [(r.id, r.status) for r in rows] != [(r.id, r.status) for r in self._rows]:
            table = self.query_one("#run-nodes", DataTable)
            cursor = table.cursor_row
            table.clear()
            self._rows = rows
            for r in rows:
                took = f"{(r.finished_at - r.started_at).total_seconds():.1f} s" if r.finished_at else "…"
                table.add_row(r.node, _(pipelines.KIND_LABELS.get(r.kind, r.kind)), str(r.attempt),
                              Text(_(pipelines.NODE_STATUS_LABELS.get(r.status, r.status)),
                                   style=STATE_STYLES.get(r.status, "")), took)
            if rows:
                table.move_cursor(row=min(cursor, len(rows) - 1))
            self._detail()
        finished = run.status in pipelines.FINISHED
        self.query_one("#run-stop", Button).disabled = finished
        waits = pipelines.waiting_node(self.storage, run.id) is not None
        self.query_one("#run-approve", Button).display = waits
        self.query_one("#run-reject", Button).display = waits
        self.query_one("#run-rerun", Button).disabled = not finished or not rows
        self.query_one("#run-explain", Button).disabled = run.status != PipelineStatus.FAILED

    def _selected(self):
        table = self.query_one("#run-nodes", DataTable)
        return self._rows[table.cursor_row] if self._rows and 0 <= table.cursor_row < len(self._rows) else None

    def _detail(self) -> None:
        node = self._selected()
        out = Text()
        if node is not None:
            for label, value, style in ((_("Given:"), node.input, ""), (_("Gave back:"), node.output, ""),
                                        (_("Error: {error}").format(error=""), node.error, "red")):
                if value:
                    out.append(label + "\n", style="bold")
                    out.append(value + "\n\n", style=style)
            if not out:
                out.append(_(pipelines.NODE_STATUS_LABELS.get(node.status, node.status)), style=theme.TEXT_MUTED)
        self.query_one("#run-detail", Static).update(out)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._detail()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        {"run-close": self.action_cancel, "run-stop": self.action_stop, "run-rerun": self.action_rerun,
         "run-explain": self.action_explain, "run-approve": lambda: self.action_answer(True),
         "run-reject": lambda: self.action_answer(False)}.get(
            event.button.id or "", lambda: None)()

    def action_answer(self, approve: bool) -> None:
        node = pipelines.answer(self.storage, self.run_id, approve)
        if node is None:
            return
        self.notify(_("Approved — the run goes on.") if approve else _("Rejected — the node fails."))
        self._rows = []
        self._refresh()

    def action_explain(self) -> None:
        from ccc.tui.workflow_ai import ExplainModal

        run = self._run()
        if run is None or run.status != PipelineStatus.FAILED:
            return
        node = self._selected()
        self.app.push_screen(ExplainModal(self.storage, self.run_id,
                                          node.node if node is not None and node.status == "error" else None))

    def action_stop(self) -> None:
        if pipelines.stop(self.storage, self.run_id):
            self.notify(_("Run {id} stops.").format(id=self.run_id))

    def action_rerun(self) -> None:
        node = self._selected()
        run = self._run()
        if node is None or run is None or run.status not in pipelines.FINISHED:
            return
        try:
            again = pipelines.rerun_from(self.storage, self.run_id, node.node)
        except ValueError as exc:
            self.notify(str(exc), severity="error")
            return
        self.notify(_("Run {id} queued — the daemon starts it.").format(id=again.id))
        self.run_id = again.id
        self._rows = []
        self.query_one(Container).border_title = _("Run {id}").format(id=again.id)
        self._refresh()

    def action_cancel(self) -> None:
        self.dismiss(None)


class WorkflowSecretsPanel(Vertical):
    """Settings → Presets: the secrets workflows use as {{secrets.NAME}} (ccc.pipeline_secrets). Names only are
    shown; a value is typed in once. Changes apply at once."""

    DEFAULT_CSS = """
    WorkflowSecretsPanel {
        height: auto;
    }
    WorkflowSecretsPanel #workflow-secrets-names {
        height: auto;
        color: $text-muted;
        margin-bottom: 1;
    }
    WorkflowSecretsPanel .workflow-secrets-buttons {
        height: 3;
        margin-bottom: 1;
    }
    WorkflowSecretsPanel .workflow-secrets-buttons Button {
        margin-right: 1;
    }
    """

    def compose(self):
        yield Static(id="workflow-secrets-names")
        yield Horizontal(Static(_("Name"), classes="settings-label"), Input(id="workflow-secret-name"),
                         classes="settings-row")
        yield Horizontal(Static(_("Value"), classes="settings-label"),
                         Input(password=True, id="workflow-secret-value"), classes="settings-row")
        yield Horizontal(Button(_("Save secret"), id="workflow-secret-save"),
                         Button(_("Remove"), id="workflow-secret-remove", classes="settings-danger"),
                         classes="workflow-secrets-buttons")
        yield Static(id="workflow-secrets-info")

    def on_mount(self) -> None:
        self._show_names()

    def _show_names(self) -> None:
        from ccc import pipeline_secrets

        names = pipeline_secrets.names()
        self.query_one("#workflow-secrets-names", Static).update(
            Text(_("Saved: {names}").format(names=", ".join(names)) if names else _("No secrets yet.")))

    def _info(self, text: str, style: str = "") -> None:
        self.query_one("#workflow-secrets-info", Static).update(Text(text, style=style))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        from ccc import pipeline_secrets

        if event.button.id not in ("workflow-secret-save", "workflow-secret-remove"):
            return
        event.stop()
        name = self.query_one("#workflow-secret-name", Input).value.strip()
        try:
            if event.button.id == "workflow-secret-save":
                value = self.query_one("#workflow-secret-value", Input)
                pipeline_secrets.set_secret(name, value.value)
                value.value = ""
                self._info(_("Secret {name} saved.").format(name=name), "green")
            elif pipeline_secrets.remove(name):
                self._info(_("Secret {name} removed.").format(name=name), "green")
            else:
                self._info(_("No secret {name}.").format(name=name), "yellow")
        except (ValueError, OSError) as exc:
            self._info(str(exc), "red")
        self._show_names()
