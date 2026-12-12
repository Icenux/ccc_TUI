"""The Agents view (g anywhere): the Claude Code subagents of a project
folder and of the user (ccc.agents). They are helpers Claude calls on its
own, each with one job; this view shows what is there and why a broken
file would be skipped. A view like Notes, not a window: the menu, the
sidebar and the other views' keys stay. The folder is the selected
conversation's when opened from one, and can be switched at the top; with
accounts added (ccc.profiles) so can the account, as each has its own
agents (its ~/.claude/agents, #375)."""
from __future__ import annotations

from pathlib import Path

from rich.text import Text
from textual.containers import Container, Horizontal, VerticalScroll
from textual.widgets import Button, DataTable, Input, Select, Static, TextArea

from ccc import agent_templates, agent_wizard, agents, keymap, model_catalog, profiles
from ccc.i18n import N_, _
from ccc.export_paths import home_short
from ccc.tui import theme
from ccc.tui.layout import CccModal, ConfirmModal, MODAL_CSS, SidebarScreen, key_names

SCOPE_LABELS = {agents.SCOPE_PROJECT: N_("project"), agents.SCOPE_USER: N_("all projects")}
PROMPT_LINES = 4


def tools_label(agent: agents.Agent) -> str:
    return ", ".join(agent.tools) if agent.tools else _("all tools")


CUSTOM = "_custom"  # the first "Start from" entry: the user's own description


class AgentCreateModal(CccModal):
    """A new agent: from a template, or from the user's own description (three plain
    questions; the prompt is an outline or written by Claude). Shows what will be
    written. Dismisses with the new file's path, or None."""

    DEFAULT_CSS = MODAL_CSS.format(cls="AgentCreateModal") + """
    AgentCreateModal > Container {
        width: 95%;
        max-width: 120;
        max-height: 95%;
        overflow-y: auto;
    }
    AgentCreateModal Select {
        margin-bottom: 1;
    }
    AgentCreateModal #agent-about, AgentCreateModal #agent-status {
        color: $text-muted;
        margin-bottom: 1;
    }
    AgentCreateModal #agent-preview {
        height: 14;
    }
    AgentCreateModal #agent-prompt {
        height: 10;
    }
    AgentCreateModal #agent-custom {
        height: auto;
    }
    AgentCreateModal #agent-generate {
        margin-bottom: 1;
    }
    AgentCreateModal .modal-hint {
        color: $text-muted;
        width: 1fr;
        padding-top: 1;
    }
    """

    BINDINGS = [
        keymap.binding("window.save", "save", _("Create"), priority=True),
        keymap.binding("window.cancel", "cancel", _("Cancel"), priority=True),
    ]

    def __init__(self, project_path: str = "", profile: str = ""):
        super().__init__()
        self.project_path = project_path
        self.profile = profile  # whose agents "all projects" are
        self.has_project = bool(project_path) and agents.folder_exists(project_path)
        self._outline = ""  # the prompt text while it is still the untouched outline
        self._generating = False

    def compose(self):
        scopes = ([(_("This project (.claude/agents)"), agents.SCOPE_PROJECT)] if self.has_project else []) + [
            (_("All projects ({folder})").format(folder=home_short(agents.user_dir(self.profile))), agents.SCOPE_USER)]
        choices = [(_("Describe it myself…"), CUSTOM)] + [(_(t.title), t.key) for t in agent_templates.TEMPLATES]
        box = Container(
            Static(_("Start from"), classes="modal-label"),
            Select(choices, value=CUSTOM, allow_blank=False, id="agent-template"),
            Static("", id="agent-about"),
            Container(
                Static(_("What is it for? Say what it does and when Claude should use it."), classes="modal-label"),
                Input(placeholder=_("e.g. Checks that every new text has an English and a Czech version"),
                      id="agent-describe"),
                Static(_("May it change anything?"), classes="modal-label"),
                Select([(_(c.label), c.key) for c in agent_wizard.ACCESS], value=agent_wizard.DEFAULT_ACCESS,
                       allow_blank=False, id="agent-access"),
                Static(_("How thorough?"), classes="modal-label"),
                Select([(_(c.label), c.key) for c in agent_wizard.EFFORT], value=agent_wizard.DEFAULT_EFFORT,
                       allow_blank=False, id="agent-effort"),
                Static(_("Its instructions (the prompt)"), classes="modal-label"),
                TextArea("", id="agent-prompt"),
                Button(_("Write the instructions with Claude"), id="agent-generate"),
                Static("", id="agent-status"),
                id="agent-custom",
            ),
            Static(_("Name (letters, digits, hyphens)"), classes="modal-label"),
            Input("my-agent", id="agent-name"),
            Static(_("Kept in"), classes="modal-label"),
            Select(scopes, value=scopes[0][1], allow_blank=False, id="agent-scope"),
            Static(_("The file"), classes="modal-label", id="agent-preview-label"),
            TextArea("", read_only=True, id="agent-preview"),
            Static("", id="agent-error", classes="modal-error"),
            Horizontal(
                Static(_("{save} create  ·  {cancel} cancel").format(
                    **key_names(self, save="window.save", cancel="window.cancel")), classes="modal-hint"),
                Button(_("Cancel"), id="agent-cancel", classes="modal-cancel"),
                Button(_("Create"), id="agent-create", classes="modal-submit"),
                classes="modal-buttons",
            ),
        )
        box.border_title = _("New agent")
        yield box

    def on_mount(self) -> None:
        self._sync_mode()
        self._refresh_outline()
        self._show()
        self.query_one("#agent-describe", Input).focus()

    # --- what is chosen -------------------------------------------------------------

    def _is_custom(self) -> bool:
        return self.query_one("#agent-template", Select).value == CUSTOM

    def _template(self) -> agent_templates.Template:
        return agent_templates.BY_KEY[self.query_one("#agent-template", Select).value]

    def _fields(self) -> tuple[str, tuple[str, ...], str, str]:
        """(description, tools, model, prompt) of the agent as it stands."""
        if not self._is_custom():
            return self._template().parts()
        access = agent_wizard.BY_ACCESS[self.query_one("#agent-access", Select).value]
        effort = agent_wizard.BY_EFFORT[self.query_one("#agent-effort", Select).value]
        return (self.query_one("#agent-describe", Input).value, access.tools, effort.model,
                self.query_one("#agent-prompt", TextArea).text)

    def _sync_mode(self) -> None:
        custom = self._is_custom()
        self.query_one("#agent-custom").display = custom
        self.query_one("#agent-preview").display = not custom
        self.query_one("#agent-preview-label").display = not custom
        self.query_one("#agent-about").display = not custom

    def _refresh_outline(self) -> None:
        """Keep the starting prompt in step with the description until the user writes their own."""
        if not self._is_custom():
            return
        prompt = self.query_one("#agent-prompt", TextArea)
        if prompt.text in ("", self._outline):
            self._outline = agent_wizard.outline_prompt(self.query_one("#agent-describe", Input).value,
                                                        self.query_one("#agent-access", Select).value)
            prompt.text = self._outline

    def _show(self) -> None:
        error = self.query_one("#agent-error", Static)
        try:
            description, tools, model, prompt = self._fields()
            text = agents.render(self.query_one("#agent-name", Input).value.strip(), description, tools, model, prompt)
            error.update("")
        except ValueError as problem:
            text = ""
            error.update(str(problem) if not self._is_custom() or self.query_one("#agent-describe", Input).value.strip()
                         else "")
        if not self._is_custom():
            t = self._template()
            self.query_one("#agent-about", Static).update(_("Tools: {tools} · model: {model}").format(
                tools=", ".join(t.tools), model=t.model or _("the session's")))
            self.query_one("#agent-preview", TextArea).text = text

    # --- events ---------------------------------------------------------------------

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "agent-template":
            # A name still equal to the previous suggestion follows the choice; one the user typed stays.
            name = self.query_one("#agent-name", Input)
            if name.value in agent_templates.BY_KEY or name.value == "my-agent":
                name.value = "my-agent" if event.value == CUSTOM else event.value
            self._sync_mode()
        self._refresh_outline()
        self._show()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "agent-describe":
            self._refresh_outline()
        if event.input.id in ("agent-name", "agent-describe"):
            self._show()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "agent-create":
            self.action_save()
        elif event.button.id == "agent-cancel":
            self.action_cancel()
        elif event.button.id == "agent-generate":
            self._generate()

    def _generate(self) -> None:
        """Ask Claude for the prompt; the answer replaces the text for the user to read and change."""
        if self._generating:
            return
        job = self.query_one("#agent-describe", Input).value
        tools = agent_wizard.BY_ACCESS[self.query_one("#agent-access", Select).value].tools
        status = self.query_one("#agent-status", Static)
        if not job.strip():
            status.update(Text(_("Describe what the agent is for first."), style="red"))
            return
        self._generating = True
        self.query_one("#agent-generate", Button).disabled = True
        status.update(_("Claude is writing the instructions…"))
        self.run_worker(self._generate_prompt(job, tools), exclusive=True)

    async def _generate_prompt(self, job: str, tools: tuple[str, ...]) -> None:
        try:
            text = await agent_wizard.generate_prompt(job, tools)
            message, style = _("Written by Claude — read it and change what you want."), ""
        except ValueError as problem:
            text, message, style = "", str(problem), "red"
        if not self.is_attached:
            return
        self._generating = False
        self.query_one("#agent-generate", Button).disabled = False
        if text:
            self.query_one("#agent-prompt", TextArea).text = text
            self._outline = ""  # no longer the outline: not replaced when the description changes
        self.query_one("#agent-status", Static).update(Text(message, style=style))

    def action_save(self) -> None:
        description, tools, model, prompt = self._fields()
        error = self.query_one("#agent-error", Static)
        if self._is_custom() and not prompt.strip():
            error.update(_("The agent needs instructions: write them, or let Claude write them."))
            return
        try:
            path, new_folder = agents.write_agent(
                self.query_one("#agent-name", Input).value.strip(), description, tools, model, prompt,
                self.query_one("#agent-scope", Select).value, self.project_path, self.profile)
        except ValueError as problem:
            error.update(str(problem))
            return
        if new_folder:
            self.app.notify(_("Claude Code only watches agent folders that existed when it started: restart it "
                              "where it is already running to load this agent."), severity="warning", timeout=12)
        self.dismiss(str(path))

    def action_cancel(self) -> None:
        self.dismiss(None)


class AgentEditModal(CccModal):
    """Change an existing agent's description, tools, model and prompt. The name, the file and every
    other field of the file stay as they are. Dismisses with True when saved, else None."""

    DEFAULT_CSS = MODAL_CSS.format(cls="AgentEditModal") + """
    AgentEditModal > Container {
        width: 95%;
        max-width: 120;
        max-height: 95%;
        overflow-y: auto;
    }
    AgentEditModal Select {
        margin-bottom: 1;
    }
    AgentEditModal #agent-edit-file, AgentEditModal .modal-hint {
        color: $text-muted;
    }
    AgentEditModal #agent-edit-file {
        margin-bottom: 1;
    }
    AgentEditModal #agent-edit-prompt {
        height: 14;
    }
    AgentEditModal .modal-buttons .modal-hint {
        width: 1fr;
        padding-top: 1;
    }
    """

    BINDINGS = [
        keymap.binding("window.save", "save", _("Save"), priority=True),
        keymap.binding("window.cancel", "cancel", _("Cancel"), priority=True),
    ]

    def __init__(self, agent: agents.Agent):
        super().__init__()
        self.agent = agent

    def compose(self):
        a = self.agent
        choices = agents.model_choices()  # Anthropic's models with versions (#131)
        models = choices + ([a.model] if a.model not in choices else [])
        box = Container(
            Static(f"{a.name}  ·  {agents.display_path(a)}", id="agent-edit-file"),
            Static(_("What is it for? Say what it does and when Claude should use it."), classes="modal-label"),
            Input(a.description, id="agent-edit-description"),
            Static(_("Tools (comma-separated; empty = every tool)"), classes="modal-label"),
            Input(", ".join(a.tools or ()), placeholder="Read, Grep, Glob", id="agent-edit-tools"),
            Static(_("Model"), classes="modal-label"),
            Select([(model_catalog.label(m) if m else _("the session's"), m) for m in models], value=a.model, allow_blank=False,
                   id="agent-edit-model"),
            Static(_("Its instructions (the prompt)"), classes="modal-label"),
            TextArea(a.prompt, id="agent-edit-prompt"),
            Static("", id="agent-edit-error", classes="modal-error"),
            Horizontal(
                Static(_("{save} save  ·  {cancel} cancel  ·  {editor} editor").format(
                    **key_names(self, save="window.save", cancel="window.cancel", editor="app.external_editor")), classes="modal-hint"),
                Button(_("Cancel"), id="agent-edit-cancel", classes="modal-cancel"),
                Button(_("Save"), id="agent-edit-save", classes="modal-submit"),
                classes="modal-buttons",
            ),
        )
        box.border_title = _("Edit agent")
        yield box

    def on_mount(self) -> None:
        self.query_one("#agent-edit-description", Input).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "agent-edit-save":
            self.action_save()
        elif event.button.id == "agent-edit-cancel":
            self.action_cancel()

    def action_save(self) -> None:
        names = tuple(t.strip() for t in self.query_one("#agent-edit-tools", Input).value.split(",") if t.strip())
        try:
            agents.update_agent(
                self.agent, self.query_one("#agent-edit-description", Input).value, names or None,
                self.query_one("#agent-edit-model", Select).value,
                self.query_one("#agent-edit-prompt", TextArea).text)
        except ValueError as problem:
            self.query_one("#agent-edit-error", Static).update(str(problem))
            return
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(None)


def project_folders(storage, first: str = "") -> list[str]:
    """The folders to look for project agents in: those of the conversations (not archived), `first` at the top."""
    folders: list[str] = []
    for queue in storage.list_queues():
        if not queue.archived and queue.project_path and queue.project_path not in folders:
            folders.append(queue.project_path)
    folders.sort(key=lambda f: home_short(Path(f)).lower())
    if first:
        folders = [first] + [f for f in folders if f != first]
    return folders


class AgentsScreen(SidebarScreen):
    VIEW = "agents"

    BINDINGS = [
        keymap.binding("screen.back", "back", _("Back"), show=False),
        keymap.binding("agents.add", "add", _("Add")),
        keymap.binding("agents.edit", "edit", _("Edit")),
        keymap.binding("agents.delete", "delete", _("Delete")),
    ]

    DEFAULT_CSS = """
    AgentsScreen #main {
        padding: 0 1;
    }
    AgentsScreen #agents-head {
        height: 2;
        padding: 1 0 0 0;
        color: $ccc-text-muted;
        text-style: bold;
    }
    AgentsScreen #agents-project, AgentsScreen #agents-account {
        width: 1fr;
        max-width: 90;
        margin-bottom: 1;
    }
    AgentsScreen #agents-table {
        height: 1fr;
        background: transparent;
    }
    AgentsScreen #agents-table > .datatable--cursor {
        background: $ccc-selection;
        color: $ccc-accent;
        text-style: bold;
    }
    AgentsScreen #agents-detail-box {
        height: auto;
        max-height: 45%;
        border-top: solid $ccc-line;
        padding: 0 1;
    }
    AgentsScreen #agents-detail {
        height: auto;
        min-height: 6;
        color: $ccc-text-muted;
    }
    AgentsScreen #agents-foot {
        height: auto;
        color: $ccc-text-muted;
    }
    """

    def __init__(self, storage, project_path: str = "", profile: str | None = None):
        super().__init__(storage)
        self.project_path = project_path
        # The account whose own agents are listed: the selected conversation's (`profile`),
        # else the one new conversations run under; one no longer listed is the inherited one.
        accounts = self._accounts()
        wanted = profiles.default_name() if profile is None else profile
        self.profile = wanted if wanted in accounts else ""
        self._folders = project_folders(storage, project_path)
        if not self.project_path and self._folders:
            self.project_path = self._folders[0]
        self._agents: list[agents.Agent] = []

    def compose_main(self):
        yield Static(id="agents-head")
        options = [(home_short(Path(f)), f) for f in self._folders]
        yield Select(options, value=self.project_path if self.project_path else Select.NULL, allow_blank=not options,
                     prompt=_("no conversation folder"), id="agents-project")
        accounts = self._accounts()
        if accounts:  # only when accounts were added: nobody else sees a change
            yield Select([(_("account ccc was started with"), "")] + [(name, name) for name in accounts],
                         value=self.profile if self.profile in accounts else "", allow_blank=False,
                         id="agents-account")
        yield DataTable(id="agents-table", cursor_type="row")
        yield VerticalScroll(Static("", id="agents-detail"), id="agents-detail-box")  # no `with`: this is not compose()
        yield Static(id="agents-foot")

    def on_mount(self) -> None:
        table = self.query_one("#agents-table", DataTable)
        table.zebra_stripes = False
        table.add_columns(_("Agent"), _("Where"), _("Model"), _("What it is for"))
        self._refresh()
        table.focus()

    def default_project_path(self) -> str:
        return self.project_path

    @staticmethod
    def _accounts() -> list[str]:
        """The added Claude accounts (each has agents of its own); not agents that aren't Claude Code."""
        return [p.name for p in profiles.list_profiles() if not p.is_command]

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "agents-account":
            event.stop()
            if event.value is not Select.NULL and event.value != self.profile:
                self.profile = str(event.value)
                self._refresh()
            return
        if event.select.id != "agents-project" or event.value in (Select.NULL, self.project_path):
            return
        event.stop()
        self.project_path = str(event.value)
        self._refresh()
        self.query_one("#agents-table", DataTable).focus()

    def _refresh(self, select_path: str | None = None) -> None:
        table = self.query_one("#agents-table", DataTable)
        self._agents = agents.list_agents(self.project_path, self.profile)
        table.clear()
        for a in self._agents:
            name = Text(a.name, style="red" if a.problem else ("dim" if a.overridden else ""))
            if a.problem:
                name.append("  ⚠", style="red")
            table.add_row(name, _(SCOPE_LABELS[a.scope]), a.model or "—", a.description[:80])
        if not self._agents:
            table.add_row(Text(_("no agents yet — Add one"), style="dim"), "", "", "")
        for row, a in enumerate(self._agents):
            if select_path and str(a.path) == select_path:
                table.move_cursor(row=row)
        keys = self._keys()
        self.query_one("#agents-head", Static).update(Text.assemble(
            (_("AGENTS"), "bold"), "   ", (_("helpers Claude Code can call"), theme.TEXT_MUTED)))
        self.query_one("#agents-foot", Static).update(Text.assemble(
            ("↑↓", "bold"), " ", _("move"), "     ", ("↵", "bold"), " ", _("edit"), "     ",
            (keymap.pretty(keys["agents.add"]), "bold"), " ", _("add"), "     ",
            (keymap.pretty(keys["agents.delete"]), "bold"), " ", _("delete"), style=theme.TEXT_MUTED))
        self._show_detail()

    def selected(self) -> agents.Agent | None:
        row = self.query_one("#agents-table", DataTable).cursor_row
        return self._agents[row] if row is not None and row < len(self._agents) else None

    def _show_detail(self) -> None:
        a = self.selected()
        detail = self.query_one("#agents-detail", Static)
        if a is None:
            detail.update(_("An agent is a helper with one job. Claude Code calls it on its own when the task "
                            "fits its description; its files are in .claude/agents (this project) or "
                            "{folder} (all projects).").format(folder=home_short(agents.user_dir(self.profile))))
            return
        lines = [Text(agents.display_path(a), style="bold")]
        if a.problem:
            lines.append(Text(_("Claude Code skips this file: {problem}").format(problem=_(a.problem)), style="red"))
        elif a.overridden:
            lines.append(Text(_("An agent of the same name closer to the project wins; this one is not used."),
                              style="yellow"))
        lines.append(Text(_("Tools: {tools}").format(tools=tools_label(a))))
        prompt = [line for line in a.prompt.splitlines() if line.strip()][:PROMPT_LINES]
        if prompt:
            lines.append(Text("\n".join(line[:140] for line in prompt), style="dim"))
        detail.update(Text("\n").join(lines))

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id != "agents-table":
            return
        event.stop()
        self.action_edit() if self._agents else self.action_add()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id == "agents-table":
            self._show_detail()

    def action_agents(self) -> None:
        """Already here: the key only brings the list back into focus."""
        self.query_one("#agents-table", DataTable).focus()

    def action_add(self) -> None:
        def created(path: str | None) -> None:
            if path:
                self._refresh(select_path=path)

        self.app.push_screen(AgentCreateModal(self.project_path, self.profile), created)

    def action_edit(self) -> None:
        a = self.selected()
        if a is None:
            return
        if agents.valid_name(a.name):  # the name is the file's own field: not changed here
            self.notify(_("Change the name in an editor first: {problem}").format(problem=_(agents.valid_name(a.name))),
                        severity="warning")
            return

        def saved(done: bool | None) -> None:
            if done:
                self._refresh(select_path=str(a.path))
                self.notify(_("Saved. Claude Code picks the change up within seconds."))

        self.app.push_screen(AgentEditModal(a), saved)

    def action_delete(self) -> None:
        a = self.selected()
        if a is None:
            return

        def answered(yes: bool) -> None:
            if not yes:
                return
            try:
                kept = agents.delete_agent(a)
            except ValueError as problem:
                self.notify(str(problem), severity="error")
                return
            self._refresh()
            self.notify(_("Removed. The file is kept in {path} if you want it back.").format(
                path=agents.display_path_of(kept)))

        self.app.push_screen(ConfirmModal(
            _("Delete agent"), _("Remove the agent “{name}” ({file})? Claude Code stops finding it; the file is moved "
                                 "to ccc's own folder, not deleted for good.").format(
                                     name=a.name, file=agents.display_path(a))), answered)
