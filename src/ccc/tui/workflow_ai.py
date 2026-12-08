"""Claude in the Workflow view (#395): a workflow from your words, or a
change of the selected one (a in the view), and why a run failed with a
fix (a in a run). Claude only reads (ccc.pipeline_builder); what it
proposes is shown — in full, or how it differs — and saved only by you."""
from __future__ import annotations

from rich.text import Text
from textual.containers import Container, Horizontal, VerticalScroll
from textual.widgets import Button, Select, Static, TextArea

from ccc import keymap, pipeline_builder, pipelines
from ccc.i18n import _
from ccc.tui.layout import MODAL_CSS, CccModal

CSS = """
{cls} > Container {{
    width: 90%;
    height: 90%;
}}
{cls} #ai-preview-box {{
    height: 1fr;
    border-top: solid $ccc-line;
}}
{cls} .modal-buttons {{
    height: 3;
}}
{cls} .modal-buttons Button {{
    margin-left: 1;
}}
"""


def _diff_text(text: str) -> Text:
    out = Text()
    for line in text.splitlines():
        style = "green" if line.startswith("+") and not line.startswith("+++") else (
            "red" if line.startswith("-") and not line.startswith("---") else "")
        out.append(line + "\n", style=style)
    return out


class BuilderModal(CccModal):
    """Describe a workflow (or a change of the selected one); Claude writes it; Save keeps it. Dismisses the name."""

    DEFAULT_CSS = MODAL_CSS.format(cls="BuilderModal") + CSS.format(cls="BuilderModal") + """
    BuilderModal #ai-description {
        height: 6;
    }
    """
    BINDINGS = [keymap.binding("window.cancel", "cancel", _("Cancel")),
                keymap.binding("window.save", "save", _("Save"))]

    def __init__(self, storage, existing: dict | None = None):
        super().__init__()
        self.storage = storage
        self.existing = existing
        self.proposed: dict | None = None
        self._asked_for: dict | None = None

    def compose(self):
        modes = [(_("A new workflow"), "new")]
        if self.existing:
            modes.append((_("Change “{name}”").format(name=pipelines.title(self.existing)), "change"))
        box = Container(
            Select(modes, value=modes[-1][1], allow_blank=False, id="ai-mode"),
            Static(_("What should it do? (what starts it, what it calls, what it tells you)"), classes="modal-label"),
            TextArea(id="ai-description"),
            Static("", id="ai-status"),
            VerticalScroll(Static(id="ai-preview"), id="ai-preview-box"),
            Horizontal(Button(_("Cancel"), id="ai-cancel", classes="modal-cancel"),
                       Button(_("Ask Claude"), id="ai-ask"),
                       Button(_("Save"), id="ai-save", classes="modal-submit", disabled=True),
                       classes="modal-buttons"),
        )
        box.border_title = _("Workflow with Claude")
        yield box

    def on_mount(self) -> None:
        self.query_one("#ai-description", TextArea).focus()

    def _mode(self) -> str:
        value = self.query_one("#ai-mode", Select).value
        return value if isinstance(value, str) else "new"

    def _status(self, text: str, style: str = "") -> None:
        self.query_one("#ai-status", Static).update(Text(text, style=style))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        {"ai-cancel": self.action_cancel, "ai-ask": self.ask, "ai-save": self.action_save}.get(
            event.button.id or "", lambda: None)()

    def ask(self) -> None:
        description = self.query_one("#ai-description", TextArea).text
        existing = self.existing if self._mode() == "change" else None
        self.query_one("#ai-ask", Button).disabled = True
        self.query_one("#ai-save", Button).disabled = True
        self._status(_("Claude is writing the workflow…"), "yellow")
        self.run_worker(self._ask(description, existing), exclusive=True, group="workflow-ai")

    async def _ask(self, description: str, existing: dict | None) -> None:
        try:
            proposed = await pipeline_builder.propose(description, existing)
        except ValueError as exc:
            self._status(str(exc), "red")
            self.query_one("#ai-ask", Button).disabled = False
            return
        if existing is not None:
            proposed["name"] = existing["name"]
        self.proposed, self._asked_for = proposed, existing
        preview = (_diff_text(pipeline_builder.diff(existing, proposed)) if existing
                   else Text(pipelines.details(proposed)))
        self.query_one("#ai-preview", Static).update(preview)
        self._status(_("Read it; Save keeps it, Ask Claude again writes it anew (say more above)."), "green")
        self.query_one("#ai-ask", Button).disabled = False
        self.query_one("#ai-save", Button).disabled = False

    def action_save(self) -> None:
        if self.proposed is None:
            return
        name = self.proposed["name"]
        if self._asked_for is None and self.storage.find_pipeline(name) is not None:
            self._status(_("You have a workflow “{name}” already — say another name above and ask again.").format(
                name=name), "red")
            return
        pipelines.save(self.storage, self.proposed)
        self.dismiss(name)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ExplainModal(CccModal):
    """Why a run failed (Claude looks at the node, what it got and the error) and, when the workflow can be fixed,
    the fix to apply. Dismisses the workflow's name when the fix was saved."""

    DEFAULT_CSS = MODAL_CSS.format(cls="ExplainModal") + CSS.format(cls="ExplainModal")
    BINDINGS = [keymap.binding("window.cancel", "cancel", _("Close"))]

    def __init__(self, storage, run_id: int, node_id: str | None):
        super().__init__()
        self.storage = storage
        self.run_id = run_id
        self.node_id = node_id
        self.fixed: dict | None = None

    def compose(self):
        box = Container(
            Static(_("Claude is looking at the run…"), id="ai-status"),
            VerticalScroll(Static(id="ai-preview"), id="ai-preview-box"),
            Horizontal(Button(_("Close"), id="ai-cancel", classes="modal-cancel"),
                       Button(_("Apply the fix"), id="ai-apply", classes="modal-submit", disabled=True),
                       classes="modal-buttons"),
        )
        box.border_title = _("Why run {id} failed").format(id=self.run_id)
        yield box

    def on_mount(self) -> None:
        self.run_worker(self._explain(), exclusive=True, group="workflow-explain")

    async def _explain(self) -> None:
        status = self.query_one("#ai-status", Static)
        try:
            explanation, fixed = await pipeline_builder.explain(self.storage, self.run_id, self.node_id)
        except ValueError as exc:
            status.update(Text(str(exc), style="red"))
            return
        run = self.storage.find_pipeline_run(self.run_id)
        out = Text(explanation + "\n")
        if fixed is not None and run is not None:
            fixed["name"] = run.pipeline
            current = self.storage.find_pipeline(run.pipeline)
            out.append("\n" + _("The fix:") + "\n", style="bold")
            out.append_text(_diff_text(pipeline_builder.diff(current.definition if current else run.definition,
                                                             fixed)))
            self.fixed = fixed
            self.query_one("#ai-apply", Button).disabled = False
        status.update(Text(_("Claude's answer:"), style="bold"))
        self.query_one("#ai-preview", Static).update(out)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ai-cancel":
            self.action_cancel()
        elif event.button.id == "ai-apply" and self.fixed is not None:
            pipelines.save(self.storage, self.fixed)
            self.notify(_("Workflow “{name}” saved.").format(name=self.fixed["name"]))
            self.dismiss(self.fixed["name"])

    def action_cancel(self) -> None:
        self.dismiss(None)
