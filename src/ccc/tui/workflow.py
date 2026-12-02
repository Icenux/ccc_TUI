"""The workflow window (w in Conversations / queue detail): run a chain
of agents on the conversation's task — plan, your approval, build, check,
parallel reviews, arbiter — and follow every step (ccc.workflows; the
daemon runs it). At a gate you approve or reject here."""
from __future__ import annotations

from datetime import datetime

from rich.text import Text
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Select, Static, TextArea

from ccc import keymap, workflows
from ccc.i18n import N_, _
from ccc.models import WorkflowRun, WorkflowStatus
from ccc.schedule import format_when
from ccc.tui.layout import CccModal, MODAL_CSS

REFRESH_SECONDS = 2.0
OUTPUT_CHARS = 2000
STATUS_STYLES = {WorkflowStatus.RUNNING: "bold yellow", WorkflowStatus.WAITING: "bold magenta",
                 WorkflowStatus.PASSED: "bold green", WorkflowStatus.FAILED: "bold red",
                 WorkflowStatus.STOPPED: "dim", WorkflowStatus.ERROR: "bold red"}
VERDICT_STYLES = {"PASS": "green", "FAIL": "red", "PARTIAL": "yellow", "APPROVED": "green", "REJECTED": "red"}
EVENT_LABELS = {"running": N_("running…"), "done": N_("done"), "error": N_("error"), "waiting": N_("waits for you")}


def status_text(run: WorkflowRun) -> Text:
    return Text(_(workflows.STATUS_LABELS[run.status]), style=STATUS_STYLES[run.status])


def graph(run: WorkflowRun) -> Text:
    """The run's steps with where it is: ✓ done · ▶ now · ⏸ waits · ○ to come."""
    parts = []
    for n, step in enumerate(run.template["steps"]):
        label = _(workflows.KIND_LABELS[step["type"]])
        if step["type"] == "review":
            label += f" ×{len(step['reviewers'])}"
        if n < run.step or run.status == WorkflowStatus.PASSED:
            parts.append(Text(f"✓ {label}", style="green"))
        elif n == run.step and run.status == WorkflowStatus.WAITING:
            parts.append(Text(f"⏸ {label}", style="bold magenta"))
        elif n == run.step and run.status == WorkflowStatus.RUNNING:
            parts.append(Text(f"▶ {label}", style="bold yellow"))
        elif n == run.step:
            parts.append(Text(f"✖ {label}", style="red"))
        else:
            parts.append(Text(f"○ {label}", style="dim"))
    return Text("  →  ").join(parts)


class WorkflowModal(CccModal):
    DEFAULT_CSS = MODAL_CSS.format(cls="WorkflowModal") + """
    WorkflowModal > Container {
        width: 98%;
        max-width: 150;
        height: 98%;
    }
    WorkflowModal TextArea {
        height: 3;
    }
    WorkflowModal Select {
        margin-bottom: 0;
    }
    WorkflowModal #workflow-preview {
        color: $text-muted;
        margin-bottom: 1;
    }
    WorkflowModal .workflow-row {
        height: auto;
    }
    WorkflowModal #workflow-check {
        width: 1fr;
    }
    WorkflowModal #workflow-rounds {
        width: 10;
        margin-left: 1;
    }
    WorkflowModal .workflow-rounds-label {
        width: auto;
        padding: 1 0 0 1;
        color: $text-muted;
    }
    WorkflowModal #workflow-table {
        height: 5;
        margin-bottom: 1;
    }
    WorkflowModal #workflow-table > .datatable--cursor {
        background: $ccc-selection;
        color: white;
        text-style: bold;
    }
    WorkflowModal #workflow-detail-box {
        height: 1fr;
        border: solid $ccc-line;
        padding: 0 1;
    }
    WorkflowModal .workflow-actions {
        height: 3;
        margin-top: 1;
    }
    WorkflowModal .workflow-actions Button {
        height: 3;
        margin-right: 1;
    }
    WorkflowModal #workflow-note {
        width: 1fr;
        margin-bottom: 0;
    }
    """

    BINDINGS = [
        keymap.binding("window.save", "start", _("Start"), priority=True),
        keymap.binding("window.cancel", "close", _("Close"), priority=True),
    ]

    def __init__(self, storage, queue_id: int):
        super().__init__()
        self.storage = storage
        self.queue_id = queue_id
        self._ids: list[int] = []

    def compose(self):
        queue = self.storage.get_queue(self.queue_id)
        found = workflows.templates(self.storage)
        box = Container(
            Select([(workflows.title(name, d), name) for name, d in found.items()], value=next(iter(found)),
                   allow_blank=False, id="workflow-template"),
            Static("", id="workflow-preview"),
            TextArea(id="workflow-task"),
            Horizontal(
                Input(placeholder=_("Check command for its check step, e.g. pytest -q (optional)"),
                      id="workflow-check"),
                Input("", id="workflow-rounds", type="integer"),
                Static(_("rounds"), classes="workflow-rounds-label"),
                classes="workflow-row",
            ),
            DataTable(id="workflow-table", cursor_type="row"),
            VerticalScroll(Static("", id="workflow-detail"), id="workflow-detail-box"),
            Horizontal(
                Button(_("Start"), id="workflow-start"),
                Input(placeholder=_("Note for the next step (optional)"), id="workflow-note"),
                Button(_("Approve"), id="workflow-approve", classes="workflow-ok"),
                Button(_("Reject"), id="workflow-reject", classes="workflow-danger"),
                Button(_("Stop"), id="workflow-stop", classes="workflow-danger"),
                classes="workflow-actions",
            ),
        )
        box.border_title = _("Workflow — {name}").format(name=queue.name)
        yield box

    def on_mount(self) -> None:
        for button in self.query(".workflow-actions Button"):
            button.can_focus = False
        self.query_one("#workflow-task", TextArea).placeholder = _(
            "The task, e.g. Add a CSV export of orders with a test")
        self.query_one("#workflow-table", DataTable).add_columns(
            _("Started"), _("Workflow"), _("Round"), _("State"), _("Task"))
        self._show_preview()
        self._refresh()
        self.set_interval(REFRESH_SECONDS, self._refresh)
        self.query_one("#workflow-task", TextArea).focus()

    def _template(self) -> tuple[str, dict]:
        name = self.query_one("#workflow-template", Select).value
        return name, workflows.templates(self.storage)[name]

    def _show_preview(self) -> None:
        name, definition = self._template()
        definition = workflows.validate(definition)
        preview = workflows.describe(definition)
        if name not in workflows.BUILT_IN:
            preview += "\n" + workflows.details(definition)  # your own template: everything it says and runs
        self.query_one("#workflow-preview", Static).update(Text(preview))  # plain text, never markup
        self.query_one("#workflow-rounds", Input).value = str(definition.get("max_rounds", 3))

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "workflow-template":
            self._show_preview()

    def _refresh(self) -> None:
        table = self.query_one("#workflow-table", DataTable)
        previous = self.selected()
        table.clear()
        items = self.storage.list_workflow_runs(self.queue_id)
        self._ids = [r.id for r in items]
        now = datetime.now()
        for r in items:
            table.add_row(format_when(r.created_at, now), r.name, f"{r.round}/{r.max_rounds}", status_text(r),
                          Text(r.task.splitlines()[0][:70]))
        if not items:
            table.add_row("", "", "", "", Text(_("no workflows yet"), style="dim"))
        elif previous is not None and previous.id in self._ids:
            table.move_cursor(row=self._ids.index(previous.id))
        running = workflows.active(self.storage, self.queue_id)
        self.query_one("#workflow-start", Button).disabled = running is not None
        self.query_one("#workflow-stop", Button).disabled = running is None
        waiting = running is not None and running.status == WorkflowStatus.WAITING
        for button in ("#workflow-approve", "#workflow-reject"):
            self.query_one(button, Button).disabled = not waiting
        self._show_detail()

    def selected(self) -> WorkflowRun | None:
        row = self.query_one("#workflow-table", DataTable).cursor_row
        if row is None or row >= len(self._ids):
            return None
        return self.storage.find_workflow_run(self._ids[row])

    def _show_detail(self) -> None:
        run = self.selected()
        detail = self.query_one("#workflow-detail", Static)
        if run is None:
            detail.update(_("A workflow sends the task through a chain of agents; only the build step changes code, "
                            "the others read. Pick a template above to see its steps."))
            return
        parts = [graph(run), Text(run.task)]
        if run.status == WorkflowStatus.WAITING:
            parts.append(Text(_("Waits for your answer: Approve or Reject below."), style="bold magenta"))
        if run.last_reason and run.status in workflows.FINISHED:
            parts.append(Text(_("Why: {reason}").format(reason=run.last_reason)))
        for event in reversed(self.storage.workflow_events(run.id)):
            head = Text.assemble(
                (f"{_(workflows.KIND_LABELS.get(event.kind, event.kind))} · {event.name}", "bold"),
                f"  ({_('round')} {event.round})  ",
                (event.verdict, VERDICT_STYLES.get(event.verdict, "")) if event.verdict else
                (_(EVENT_LABELS.get(event.status, event.status)),
                 {"error": "red", "done": "green"}.get(event.status, "yellow")),
            )
            parts.append(head)
            if event.output:
                parts.append(Text(event.output[:OUTPUT_CHARS] + (" …" if len(event.output) > OUTPUT_CHARS else ""),
                                  style="dim" if event.kind == "code" else ""))
        detail.update(Text("\n\n").join(parts))

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._show_detail()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        {"workflow-start": self.action_start, "workflow-approve": lambda: self._answer(True),
         "workflow-reject": lambda: self._answer(False), "workflow-stop": self.action_stop}.get(
            event.button.id, lambda: None)()

    def action_start(self) -> None:
        name, _definition = self._template()
        rounds = self.query_one("#workflow-rounds", Input).value
        try:
            workflows.start(self.storage, self.queue_id, name, self.query_one("#workflow-task", TextArea).text,
                            self.query_one("#workflow-check", Input).value, int(rounds) if rounds.isdigit() else None)
        except ValueError as error:
            self.notify(str(error), severity="warning")
            return
        self.notify(_("Workflow started — the daemon runs its steps."))
        self._refresh()
        self.query_one("#workflow-table", DataTable).move_cursor(row=0)

    def _answer(self, approve: bool) -> None:
        note = self.query_one("#workflow-note", Input)
        if workflows.answer_gate(self.storage, self.queue_id, approve, note.value):
            note.value = ""
            self.notify(_("Approved — the workflow goes on.") if approve else _("Rejected — the workflow stops."))
        self._refresh()

    def action_stop(self) -> None:
        if workflows.stop(self.storage, self.queue_id):
            self.notify(_("Workflow stopped."))
        self._refresh()

    def action_close(self) -> None:
        self.dismiss()


class WorkflowTemplatesPanel(Vertical):
    """Settings → Presets: the workflow templates — export one to a folder,
    import one from a file (shown in full first: a template tells the agents
    what to do and its check command runs in the project) or delete one of
    yours (`ccc workflow import | export | delete`). Changes apply at once."""

    DEFAULT_CSS = """
    WorkflowTemplatesPanel {
        height: auto;
    }
    WorkflowTemplatesPanel #workflow-templates-preview {
        height: auto;
        color: $text-muted;
        padding-left: 18;
        margin-bottom: 1;
    }
    WorkflowTemplatesPanel #workflow-templates-info {
        height: auto;
        margin-bottom: 1;
    }
    WorkflowTemplatesPanel .workflow-templates-buttons {
        height: 3;
        margin-bottom: 1;
    }
    WorkflowTemplatesPanel .workflow-templates-buttons Button {
        margin-right: 1;
    }
    """

    def __init__(self, storage):
        super().__init__()
        self.storage = storage

    def compose(self):
        from ccc.export_paths import export_folder, home_short

        options = self._options()
        yield Horizontal(Static(_("Template"), classes="settings-label"),
                         Select(options, value=options[0][1], allow_blank=False, id="workflow-templates"),
                         classes="settings-row")
        yield Static("", id="workflow-templates-preview")
        yield Horizontal(Static(_("File or folder"), classes="settings-label"),
                         Input(home_short(export_folder(self.storage)), id="workflow-templates-path"),
                         classes="settings-row")
        yield Static(_("Export writes NAME.ccc-workflow.json into the folder; Import reads a template file "
                       "and shows everything it would do before saving it."), classes="settings-hint")
        yield Horizontal(
            Button(_("Export"), id="workflow-templates-export"),
            Button(_("Import…"), id="workflow-templates-import"),
            Button(_("Delete"), id="workflow-templates-delete", classes="settings-danger"),
            classes="workflow-templates-buttons",
        )
        yield Static(id="workflow-templates-info")

    def on_mount(self) -> None:
        self.refresh_templates()

    def _options(self) -> list[tuple[str, str]]:
        return [(workflows.title(name, d) + ("" if name in workflows.BUILT_IN else f"  ({name})"), name)
                for name, d in workflows.templates(self.storage).items()]

    def refresh_templates(self, select: str | None = None) -> None:
        box = self.query_one("#workflow-templates", Select)
        current = select or (box.value if isinstance(box.value, str) else None)
        options = self._options()
        box.set_options(options)
        names = [name for _label, name in options]
        box.value = current if current in names else names[0]
        self._show_preview()

    def _selected(self) -> str:
        value = self.query_one("#workflow-templates", Select).value
        return value if isinstance(value, str) else ""

    def _show_preview(self) -> None:
        name = self._selected()
        definition = workflows.templates(self.storage).get(name)
        preview = workflows.describe(workflows.validate(definition)) if definition else ""
        self.query_one("#workflow-templates-preview", Static).update(Text(preview))
        self.query_one("#workflow-templates-delete", Button).disabled = name in workflows.BUILT_IN

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "workflow-templates":
            event.stop()
            self._show_preview()

    def _info(self, text: Text | str) -> None:
        self.query_one("#workflow-templates-info", Static).update(text)

    def _path(self) -> str:
        return self.query_one("#workflow-templates-path", Input).value.strip()

    def _export(self) -> None:
        if not self._path():
            self._info(Text(_("Fill in a folder first."), style="yellow"))
            return
        try:
            path = workflows.export_template(self.storage, self._selected(), self._path())
        except (ValueError, OSError) as exc:
            self._info(Text(_("Export failed: {error}").format(error=getattr(exc, "strerror", None) or exc), style="red"))
            return
        self._info(Text(_("Exported to {path}").format(path=path), style="green"))

    def _import(self) -> None:
        from pathlib import Path

        from ccc.tui.layout import ConfirmModal

        raw = self._path()
        if not raw:
            self._info(Text(_("Fill in the template file first."), style="yellow"))
            return
        path = Path(raw).expanduser()
        if path.is_dir():
            found = sorted(path.glob(f"*{workflows.EXPORT_SUFFIX}"))
            if len(found) != 1:
                self._info(Text(_("Name the template file — the folder has {count} of them.").format(count=len(found)),
                                style="yellow"))
                return
            path = found[0]
        try:
            data, definition = workflows.read_template(path)
        except (ValueError, OSError) as exc:
            self._info(Text(str(getattr(exc, "strerror", None) or exc), style="red"))
            return

        def answered(yes: bool | None) -> None:
            if not yes:
                self._info(Text(_("Not imported."), style="dim"))
                return
            try:
                name = workflows.import_template(self.storage, path, None, data, replace=True)
            except ValueError as exc:
                self._info(Text(str(exc), style="red"))
                return
            self.refresh_templates(select=name)
            self._info(Text(_("Template “{name}” saved.").format(name=name), style="green"))

        name = workflows.import_name(path, None, data)
        replaces = name in self.storage.workflow_templates()
        self.app.push_screen(ConfirmModal(
            _("Import a workflow template"),
            "\n".join([workflows.describe(definition), workflows.details(definition), "",
                       *([_("It replaces your template “{name}”.").format(name=name)] if replaces else []),
                       _("A template tells the agents what to do (and a check command runs in the project). "
                         "Save it?")])), answered)

    def _delete(self) -> None:
        name = self._selected()
        if not name or name in workflows.BUILT_IN:
            return
        self.storage.delete_workflow_template(name)
        self.refresh_templates()
        self._info(Text(_("Template “{name}” deleted.").format(name=name), style="green"))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        handler = {"workflow-templates-export": self._export, "workflow-templates-import": self._import,
                   "workflow-templates-delete": self._delete}.get(event.button.id or "")
        if handler:
            event.stop()
            handler()
