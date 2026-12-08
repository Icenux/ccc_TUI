"""The workflow editor (e / + in the Workflow view; #394): its name, title,
triggers (by hand, a cron schedule), how many runs at once and its inputs;
on the left its nodes (add, move up / down, delete), on the right the
selected node's form — what it waits for and the fields of its type.
Saving checks the whole workflow (ccc.pipelines.validate) and says what is
wrong; nothing is saved until it's right. Dismisses the saved name."""
from __future__ import annotations

import json

from rich.text import Text
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Checkbox, Input, OptionList, Select, Static, TextArea

from ccc import keymap, pipelines
from ccc.i18n import N_, _
from ccc.tui.layout import MODAL_CSS, CccModal

# What each type of node asks for: (key, kind of field, label). Kinds: line, area, check, choice:<…>, lines
# (NAME=value per line), headers (Name: value per line), body (text, or JSON), agent.
FIELDS: dict[str, list[tuple[str, str, str]]] = {
    "ai": [("prompt", "area", N_("Prompt ({{node.field}} puts in what another node gave back)")),
           ("agent", "agent", N_("Agent")),
           ("model", "line", N_("Model (opus, sonnet…; empty: the agent's default)")),
           ("folder", "line", N_("Folder it works in (empty: your home)")),
           ("json", "check", N_("The answer is JSON (read into .json)"))],
    "shell": [("command", "area", N_("Command (/bin/sh; put values in with | quote)")),
              ("folder", "line", N_("Folder (empty: your home)")),
              ("env", "lines", N_("Environment (NAME=value, one per line)")),
              ("allow_failure", "check", N_("A non-zero exit code doesn't fail it"))],
    "http": [("method", "choice:method", N_("Method")),
             ("url", "line", N_("URL")),
             ("headers", "headers", N_("Headers (Name: value, one per line)")),
             ("body", "body", N_("Body (text, or JSON — sent as JSON)")),
             ("allow_failure", "check", N_("Status 400 and up doesn't fail it"))],
    "if": [("value", "line", N_("Value (e.g. {{check.stdout}})")),
           ("op", "choice:op", N_("Compare")),
           ("arg", "line", N_("With"))],
    "merge": [],
    "notify": [("text", "area", N_("Text (to Telegram / Discord)"))],
    "approval": [("text", "area", N_("What to approve (sent to Telegram / Discord; answer in the run or ccc workflow "
                                     "approve)"))],
    "conversation": [("conversation", "line", N_("Conversation (its name or id)")),
                     ("prompt", "area", N_("Task for it (it goes into the conversation's queue; the node waits for "
                                           "its answer)"))],
    "workflow": [("workflow", "line", N_("Workflow to run (its name)")),
                 ("inputs", "lines", N_("Its inputs (name=value, one per line)"))],
    "wait": [("seconds", "int", N_("Seconds (0: use the time below)")),
             ("until", "line", N_("Or until (HH:MM)"))],
    "forge": [("platform", "choice:platform", N_("Where")),
              ("server", "line", N_("Forgejo server (https://…)")),
              ("repo", "line", N_("Repository (owner/name)")),
              ("action", "choice:forge", N_("What to do")),
              ("number", "line", N_("Issue / PR number")),
              ("title", "line", N_("Title")),
              ("body", "area", N_("Text")),
              ("labels", "line", N_("Labels (comma-separated)")),
              ("head", "line", N_("PR: from branch")),
              ("base", "line", N_("PR: into branch")),
              ("token_secret", "line", N_("Token: the name of a secret"))],
    "file": [("action", "choice:file", N_("What to do")),
             ("path", "line", N_("Path")),
             ("content", "area", N_("Content (write / append)"))],
    "loop": [("items", "line", N_("Items (e.g. {{issues.json}}: a list)")),
             ("node", "json", N_("The node run for each item, as JSON — {{item}} and {{index}} in it")),
             ("concurrency", "int", N_("Items at once"))],
    "set": [("values", "lines", N_("Values (name={{node.field}} or text, one per line)"))],
}
COMMON: list[tuple[str, str, str]] = [
    ("timeout", "int", N_("Timeout (seconds)")),
    ("retries", "int", N_("Retries (0–5)")),
    ("retry_delay", "int", N_("Seconds between retries")),
    ("continue_on_error", "check", N_("Go on when it fails (its error becomes its output)")),
]
NEW_NODE = {"ai": {"prompt": ""}, "shell": {"command": "echo hello"}, "http": {"url": "https://"},
            "if": {"value": "", "op": "true"}, "merge": {}, "notify": {"text": ""}, "approval": {"text": ""},
            "conversation": {"conversation": "", "prompt": ""}, "workflow": {"workflow": "", "inputs": {}},
            "wait": {"seconds": 60, "until": ""},
            "forge": {"platform": "github", "repo": "", "action": "comment", "number": "", "body": ""},
            "file": {"action": "read", "path": ""},
            "loop": {"items": "", "node": {"type": "shell", "command": "echo {{item | quote}}"}, "concurrency": 1},
            "set": {"values": {"value": ""}}}


def _pairs_text(mapping: dict[str, str], sep: str) -> str:
    return "\n".join(f"{k}{sep}{v}" for k, v in mapping.items())


def _pairs(text: str, sep: str, what: str) -> dict[str, str]:
    found = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        name, ok, value = line.partition(sep)
        if not ok or not name.strip():
            raise ValueError(_("{what}: “{line}” isn't NAME{sep}value.").format(what=what, line=line, sep=sep.strip()))
        found[name.strip()] = value.strip() if sep == ":" else value
    return found


def new_definition() -> dict:
    return {"name": "new-workflow", "title": "", "triggers": [{"type": "manual"}], "concurrency": 1, "inputs": {},
            "nodes": [{"id": "start", "type": "shell", "command": "echo hello", "after": []}]}


class WorkflowEditModal(CccModal):
    DEFAULT_CSS = MODAL_CSS.format(cls="WorkflowEditModal") + """
    WorkflowEditModal > Container {
        width: 95%;
        height: 95%;
    }
    WorkflowEditModal .edit-row {
        height: auto;
    }
    WorkflowEditModal .edit-row > Vertical {
        width: 1fr;
        height: auto;
        margin-right: 1;
    }
    WorkflowEditModal #edit-inputs, WorkflowEditModal #edit-events {
        height: 4;
    }
    WorkflowEditModal #edit-manual {
        width: 30;
    }
    WorkflowEditModal #edit-body {
        height: 1fr;
    }
    WorkflowEditModal #edit-nodes-box {
        width: 30;
        margin-right: 1;
    }
    WorkflowEditModal #edit-nodes {
        height: 1fr;
    }
    WorkflowEditModal .node-buttons Button {
        min-width: 7;
        margin-right: 1;
    }
    WorkflowEditModal .node-buttons {
        height: 3;
    }
    WorkflowEditModal #node-form {
        width: 1fr;
    }
    WorkflowEditModal #node-form TextArea {
        height: 6;
    }
    WorkflowEditModal #edit-error {
        height: auto;
        color: $ccc-error;
    }
    WorkflowEditModal .modal-buttons {
        height: 3;
    }
    WorkflowEditModal .modal-buttons Button {
        margin-left: 1;
    }
    """
    BINDINGS = [
        keymap.binding("window.cancel", "cancel", _("Cancel")),
        keymap.binding("window.save", "save", _("Save")),
    ]

    def __init__(self, storage, definition: dict | None):
        super().__init__()
        self.storage = storage
        self.original = definition["name"] if definition else None
        source = json.loads(json.dumps(definition)) if definition else new_definition()
        self.workflow = source
        self.nodes: list[dict] = source["nodes"]
        self.current = 0
        self._form_kind = ""

    # --- layout --------------------------------------------------------------------------------

    def compose(self):
        wf = self.workflow
        crons = pipelines.schedules(wf) if "triggers" in wf else []
        manual = any(t["type"] == "manual" for t in wf.get("triggers", []))
        inputs = "\n".join(f"{k}={v.get('default', '') if isinstance(v, dict) else v}"
                           for k, v in wf.get("inputs", {}).items())
        events = "\n".join(json.dumps(t, ensure_ascii=False) for t in wf.get("triggers", [])
                           if t["type"] not in ("manual", "schedule"))
        box = Container(
            Horizontal(
                Vertical(Static(_("Name (letters, digits, . _ -)"), classes="modal-label"),
                         Input(wf["name"], id="edit-name")),
                Vertical(Static(_("Title"), classes="modal-label"), Input(wf.get("title", ""), id="edit-title")),
                Vertical(Static(_("Runs at once"), classes="modal-label"),
                         Input(str(wf.get("concurrency", 1)), id="edit-concurrency", type="integer")),
                classes="edit-row"),
            Horizontal(
                Vertical(Static(_("Schedule (cron, e.g. 0 7 * * 1-5; empty: none)"), classes="modal-label"),
                         Input(", ".join(crons), id="edit-cron")),
                Vertical(Static(_("Inputs (name=default, one per line)"), classes="modal-label"),
                         TextArea(inputs, id="edit-inputs")),
                classes="edit-row"),
            Horizontal(
                Checkbox(_("Can be started by hand"), manual, id="edit-manual"),
                Vertical(Static(_("Events (one JSON trigger per line, e.g. {\"type\": \"github\", \"repo\": "
                                  "\"owner/name\", \"what\": \"issues\"} — see help)"), classes="modal-label"),
                         TextArea(events, id="edit-events")),
                classes="edit-row"),
            Horizontal(
                Vertical(
                    Static(_("NODES"), classes="modal-label"),
                    OptionList(id="edit-nodes"),
                    Horizontal(Button("+", id="node-add"), Button("↑", id="node-up"), Button("↓", id="node-down"),
                               Button("✕", id="node-delete", classes="settings-danger"), classes="node-buttons"),
                    Select([(_(pipelines.KIND_LABELS[k]), k) for k in pipelines.KINDS], value="ai",
                           allow_blank=False, id="node-add-type"),
                    id="edit-nodes-box"),
                VerticalScroll(id="node-form"),
                id="edit-body"),
            Static("", id="edit-error"),
            Horizontal(Button(_("Cancel"), id="edit-cancel", classes="modal-cancel"),
                       Button(_("Save"), id="edit-save", classes="modal-submit"), classes="modal-buttons"),
        )
        box.border_title = _("Edit workflow") if self.original else _("New workflow")
        yield box

    async def on_mount(self) -> None:
        self._fill_list()
        await self._build_form()
        self.query_one("#edit-name", Input).focus()

    def _fill_list(self) -> None:
        options = self.query_one("#edit-nodes", OptionList)
        options.clear_options()
        options.add_options([self._label(n) for n in self.nodes])
        if self.nodes:
            options.highlighted = min(self.current, len(self.nodes) - 1)

    @staticmethod
    def _label(node: dict) -> Text:
        """A node in the list — plain text: "[shell]" would be read as markup and vanish."""
        return Text.assemble(str(node.get("id", "?")), (f" · {_(pipelines.KIND_LABELS.get(node.get('type'), '?'))}",
                                                         "dim"))

    # --- the node form -------------------------------------------------------------------------

    def _field(self, key: str, kind: str, label: str, node: dict):
        value = node.get(key)
        widgets = [Static(_(label), classes="modal-label")]
        fid = f"f-{key}"
        if kind == "check":
            return [Checkbox(_(label), bool(value), id=fid)]
        if kind == "area":
            widgets.append(TextArea(value or "", id=fid))
        elif kind == "lines":
            widgets.append(TextArea(_pairs_text(value or {}, "="), id=fid))
        elif kind == "headers":
            widgets.append(TextArea(_pairs_text(value or {}, ": "), id=fid))
        elif kind == "body":
            text = value if isinstance(value, str) else (json.dumps(value, ensure_ascii=False, indent=1)
                                                         if value is not None else "")
            widgets.append(TextArea(text, id=fid))
        elif kind == "agent":
            from ccc import profiles

            options = [(_("Claude Code (default account)"), "")] + [(p.name, p.name) for p in profiles.list_profiles()]
            current = value if value in [o[1] for o in options] else ""
            widgets.append(Select(options, value=current, allow_blank=False, id=fid))
        elif kind == "json":
            widgets.append(TextArea(json.dumps(value or {}, ensure_ascii=False, indent=1), id=fid))
        elif kind.startswith("choice:"):
            choices = {"choice:method": pipelines.HTTP_METHODS, "choice:op": pipelines.OPS,
                       "choice:platform": ("github", "forgejo"), "choice:forge": pipelines.FORGE_ACTIONS,
                       "choice:file": pipelines.FILE_ACTIONS}[kind]
            default = "true" if kind == "choice:op" else choices[0]
            widgets.append(Select([(c, c) for c in choices], value=value if value in choices else default,
                                  allow_blank=False, id=fid))
        elif kind == "int":
            default = pipelines.DEFAULT_TIMEOUTS.get(node.get("type"), 60) if key == "timeout" else (
                10 if key == "retry_delay" else 60 if key == "seconds" else 1 if key == "concurrency" else 0)
            widgets.append(Input(str(value if value is not None else default), id=fid, type="integer"))
        else:
            widgets.append(Input(value or "", id=fid))
        return widgets

    async def _build_form(self) -> None:
        form = self.query_one("#node-form", VerticalScroll)
        self._form_kind = ""
        await form.remove_children()
        if not self.nodes:
            await form.mount(Static(_("No nodes — + adds one.")))
            self._form_kind = ""
            return
        node = self.nodes[self.current]
        kind = node.get("type", "shell")
        widgets = [Static(_("Id (letters, digits, _ -)"), classes="modal-label"), Input(node.get("id", ""), id="f-id"),
                   Static(_("Type"), classes="modal-label"),
                   Select([(_(pipelines.KIND_LABELS[k]), k) for k in pipelines.KINDS], value=kind,
                          allow_blank=False, id="f-type"),
                   Static(_("Waits for (node ids, comma-separated; after an if: check.true / check.false)"),
                          classes="modal-label"),
                   Input(", ".join(node.get("after", [])), id="f-after")]
        for key, field_kind, label in FIELDS[kind] + COMMON:
            widgets += self._field(key, field_kind, label, node)
        self._form_kind = kind
        await form.mount(*widgets)

    def _read_form(self) -> None:
        """The form back into the node (what can't be read stays as it was; validate() says what's wrong)."""
        if not self.nodes or not self._form_kind:
            return
        node = self.nodes[self.current]
        try:
            node["id"] = self.query_one("#f-id", Input).value.strip()
        except Exception:  # the form is being rebuilt
            return
        node["after"] = [a.strip() for a in self.query_one("#f-after", Input).value.split(",") if a.strip()]
        for key, kind, label in FIELDS[self._form_kind] + COMMON:
            widget = self.query_one(f"#f-{key}")
            if kind == "check":
                node[key] = widget.value
            elif kind == "int":
                raw = widget.value.strip()
                node[key] = int(raw) if raw.lstrip("-").isdigit() else raw
            elif kind in ("area",):
                node[key] = widget.text
            elif kind == "lines":
                node[key] = _pairs(widget.text, "=", _(label))
            elif kind == "json":
                try:
                    node[key] = json.loads(widget.text or "{}")
                except ValueError as exc:
                    raise ValueError(_("{what}: not JSON ({error}).").format(what=_(label), error=exc)) from None
            elif kind == "headers":
                node[key] = _pairs(widget.text, ":", _(label))
            elif kind == "body":
                text = widget.text.strip()
                if not text:
                    node.pop("body", None)
                    continue
                try:
                    parsed = json.loads(text)
                    node[key] = parsed if isinstance(parsed, (dict, list)) else widget.text
                except ValueError:
                    node[key] = widget.text
            elif kind in ("agent",) or kind.startswith("choice:"):
                node[key] = widget.value if isinstance(widget.value, str) else ""
            else:
                node[key] = widget.value

    def _sync(self) -> bool:
        try:
            self._read_form()
        except ValueError as exc:
            self._error(str(exc))
            return False
        return True

    # --- events --------------------------------------------------------------------------------

    async def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list.id != "edit-nodes" or event.option_index == self.current:
            return
        if not self._sync():
            event.option_list.highlighted = self.current
            return
        self.current = event.option_index
        await self._build_form()
        self._relabel()

    async def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id != "f-type" or not self.nodes or event.value == self._form_kind:
            return
        if not self._sync():
            return
        node = self.nodes[self.current]
        keep = {k: node[k] for k in ("id", "after", "title", "retries", "retry_delay", "continue_on_error") if k in node}
        node.clear()
        node.update(keep, type=event.value, **NEW_NODE[event.value])
        await self._build_form()
        self._relabel()

    def _relabel(self) -> None:
        options = self.query_one("#edit-nodes", OptionList)
        for i, node in enumerate(self.nodes):
            options.replace_option_prompt_at_index(i, self._label(node))

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        button = event.button.id or ""
        if button == "edit-cancel":
            self.action_cancel()
        elif button == "edit-save":
            self.action_save()
        elif button.startswith("node-") and self._sync():
            await self._node_button(button)

    async def _node_button(self, button: str) -> None:
        if button == "node-add":
            kind = self.query_one("#node-add-type", Select).value
            kind = kind if kind in pipelines.KINDS else "shell"
            taken = {n.get("id") for n in self.nodes}
            n = 1
            while f"{kind}{n}" in taken:
                n += 1
            after = [self.nodes[self.current]["id"]] if self.nodes else []
            self.nodes.insert(self.current + 1 if self.nodes else 0,
                              {"id": f"{kind}{n}", "type": kind, "after": after, **NEW_NODE[kind]})
            self.current = self.current + 1 if len(self.nodes) > 1 else 0
        elif button == "node-delete" and self.nodes:
            gone = self.nodes.pop(self.current)["id"]
            for node in self.nodes:  # nothing waits for a node that isn't there
                node["after"] = [a for a in node.get("after", []) if pipelines._split_ref(a)[0] != gone]
            self.current = max(0, min(self.current, len(self.nodes) - 1))
        elif button in ("node-up", "node-down") and self.nodes:
            to = self.current + (-1 if button == "node-up" else 1)
            if 0 <= to < len(self.nodes):
                self.nodes[self.current], self.nodes[to] = self.nodes[to], self.nodes[self.current]
                self.current = to
        self._fill_list()
        await self._build_form()

    # --- saving --------------------------------------------------------------------------------

    def _error(self, text: str) -> None:
        self.query_one("#edit-error", Static).update(Text(text))

    def definition(self) -> dict:
        """What the form says, as a workflow definition (not yet validated)."""
        concurrency = self.query_one("#edit-concurrency", Input).value.strip()
        triggers = []
        if self.query_one("#edit-manual", Checkbox).value:
            triggers.append({"type": "manual"})
        for cron in self.query_one("#edit-cron", Input).value.split(","):
            if cron.strip():
                triggers.append({"type": "schedule", "cron": cron.strip()})
        for n, line in enumerate(self.query_one("#edit-events", TextArea).text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                raise ValueError(_("Events, line {n}: not JSON — {{\"type\": …}} per line.").format(n=n)) from None
            if not isinstance(event, dict):
                raise ValueError(_("Events, line {n}: not JSON — {{\"type\": …}} per line.").format(n=n))
            triggers.append(event)
        old_inputs = self.workflow.get("inputs", {})
        inputs = {}
        for name, default in _pairs(self.query_one("#edit-inputs", TextArea).text, "=", _("Inputs")).items():
            spec = old_inputs.get(name) if isinstance(old_inputs.get(name), dict) else {}
            inputs[name] = {"default": default, "description": spec.get("description", "")}
        definition = {"name": self.query_one("#edit-name", Input).value.strip(),
                      "triggers": triggers, "concurrency": int(concurrency) if concurrency.isdigit() else concurrency,
                      "inputs": inputs, "nodes": self.nodes}
        title = self.query_one("#edit-title", Input).value.strip()
        if title:
            definition["title"] = title
        if self.workflow.get("description"):
            definition["description"] = self.workflow["description"]
        return definition

    def action_save(self) -> None:
        from ccc.tui.workflows_page import save_replacing

        if not self._sync():
            return
        try:
            name = save_replacing(self.storage, self.definition(), self.original)
            if any(t["type"] == "webhook" for t in self.storage.find_pipeline(name).definition["triggers"]):
                from ccc import pipeline_events

                if not pipeline_events.has_webhook_token(self.storage, name):
                    self.notify(_("It has a webhook: u in the Workflow tab gives its token and address."))
        except ValueError as exc:
            self._error(str(exc))
            return
        self.dismiss(name)

    def action_cancel(self) -> None:
        self.dismiss(None)
