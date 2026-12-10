"""Claude accounts in Settings → Accounts (ccc.profiles, #239): the list,
the default account of new conversations, forgetting one, and adding one —
first of all a folder Claude Code already uses on this computer
(~/.claude-NAME, signed in there before), so nothing has to be typed in a
terminal. Signing in (`claude auth login`, ccc steps aside meanwhile),
connecting Claude Code's status line (ccc.statusline) and adding another
agent / API (AgentApiModal) are here too, and whether ccc may move a
conversation to another account by itself at a usage limit (#416). Changes apply at once, like
`ccc profile`."""
from __future__ import annotations

import subprocess
from pathlib import Path

from rich.text import Text
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Checkbox, DataTable, Input, Select, Static, TextArea

from ccc import account_switch, keymap, profiles, statusline
from ccc.export_paths import home_short
from ccc.i18n import _
from ccc.tui.layout import CccModal, ConfirmModal, MODAL_CSS

DEFAULT_KEY = "-default-"  # the row of the account ccc was started with (profiles.DEFAULT)


class AccountsPanel(Vertical):
    DEFAULT_CSS = """
    AccountsPanel {
        height: auto;
    }
    AccountsPanel #accounts-table {
        height: auto;
        max-height: 12;
        margin-bottom: 1;
    }
    AccountsPanel #accounts-info {
        height: auto;
        margin-bottom: 1;
    }
    AccountsPanel .accounts-buttons {
        height: 3;
        margin-bottom: 1;
    }
    AccountsPanel .accounts-buttons Button {
        margin-right: 1;
    }
    AccountsPanel .accounts-heading {
        text-style: bold;
        color: $ccc-text-muted;
    }
    """

    def __init__(self, storage=None):
        super().__init__()
        self.storage = storage  # None: the switch at a limit isn't offered (it lives in ccc's database)

    def compose(self):
        yield DataTable(id="accounts-table", cursor_type="row", zebra_stripes=True)
        yield Horizontal(Static(_("Colour"), classes="settings-label"),
                         Select(self._color_options(), prompt=_("no colour"), id="accounts-color"),
                         classes="settings-row")
        yield Static(_("The names of the account's conversations are shown in this colour, so you see "
                       "which account each one runs under."), classes="settings-hint")
        yield Horizontal(
            Button(_("Default for new conversations ★"), id="accounts-default"),
            Button(_("Sign in"), id="accounts-login"),
            Button(_("Connect status line"), id="accounts-statusline"),
            Button(_("Forget"), id="accounts-remove", classes="settings-danger"),
            classes="accounts-buttons",
        )
        yield Static(_("Sign in runs Claude Code's sign-in for the account (ccc steps aside until it's done). "
                       "The status line tells ccc how full a conversation's context is; a status line of "
                       "your own stays, ccc hands it over."), classes="settings-hint")
        yield Static(id="accounts-info")
        if self.storage is not None:
            yield Checkbox(_("At a usage limit, move the conversation to another account with room left"),
                           value=account_switch.globally_allowed(self.storage), id="accounts-switch-at-limit")
            yield Static(_("With its whole history, to the signed-in Claude account that is least used; with none, "
                           "it waits for the reset. A conversation may say otherwise for itself (New conversation, "
                           "s in its Tasks)."), classes="settings-hint")
        yield Static(_("Add an account"), classes="accounts-heading")
        yield Horizontal(Static(_("Found"), classes="settings-label"),
                         Select([], prompt=_("choose…"), id="accounts-found"), classes="settings-row")
        yield Static(_("Claude Code folders already on this computer (~/.claude-NAME) — signed in there, "
                       "they work right away."), classes="settings-hint")
        yield Horizontal(Static(_("Name"), classes="settings-label"),
                         Input(placeholder=_("e.g. work"), id="accounts-name"), classes="settings-row")
        yield Horizontal(Static(_("Folder"), classes="settings-label"),
                         Input(placeholder=_("empty = ~/.claude-NAME"), id="accounts-folder"), classes="settings-row")
        yield Static(_("A new folder has no login yet: select it in the list and press Sign in."),
                     classes="settings-hint")
        yield Horizontal(Button(_("Add account"), id="accounts-add", classes="modal-submit"),
                         Button(_("Add agent / API…"), id="accounts-add-api"),
                         classes="accounts-buttons")

    def on_mount(self) -> None:
        table = self.query_one("#accounts-table", DataTable)
        table.add_columns(_("Account"), _("Colour"), _("Folder"), _("Signed in"), _("Status line"), _("Default"))
        self.refresh_list()

    # --- the list ---------------------------------------------------------

    def refresh_list(self, select: str | None = None) -> None:
        table = self.query_one("#accounts-table", DataTable)
        if select is None and table.row_count:
            select = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        table.clear()
        default = profiles.default_name()
        keys = [DEFAULT_KEY]
        table.add_row(self._name_cell(_("(as ccc was started)"), ""), self._color_cell(""),
                      home_short(profiles.default_config_dir()), "", self._statusline_cell(profiles.default_config_dir()),
                      "" if default else "★", key=DEFAULT_KEY)
        for profile in profiles.list_profiles():
            if profile.is_command:
                signed, line = _("agent / API"), Text("—", style="dim")
            else:
                signed = {True: "✓", False: _("✗ not signed in"), None: "?"}[profiles.has_credentials_file(profile.name)]
                line = self._statusline_cell(profile.config_dir)
            table.add_row(self._name_cell(profile.name, profile.name), self._color_cell(profile.name),
                          home_short(profile.config_dir), signed, line,
                          "★" if profile.name == default else "", key=profile.name)
            keys.append(profile.name)
        if select in keys:
            table.move_cursor(row=keys.index(select))
        self._show_color()
        self._show_buttons()
        self._refresh_found()

    @staticmethod
    def _statusline_cell(config_dir: Path) -> Text:
        connected = statusline.is_connected(config_dir)
        if connected is None:
            return Text(_("? unreadable"), style="red")
        return Text("✓", style="green") if connected else Text("—", style="dim")

    def _show_buttons(self) -> None:
        """What the selected account can do: an agent / API has no sign-in or status line."""
        name = self._selected()
        profile = profiles.get(name) if name else None
        command = profile is not None and profile.is_command
        self.query_one("#accounts-remove", Button).disabled = not name
        self.query_one("#accounts-login", Button).disabled = command
        line = self.query_one("#accounts-statusline", Button)
        line.disabled = command
        connected = not command and statusline.is_connected(profiles.config_dir(name)) is True
        line.label = _("Disconnect status line") if connected else _("Connect status line")

    # --- colours ----------------------------------------------------------

    @staticmethod
    def _color_options() -> list[tuple[Text, str]]:
        return [(Text.assemble(("■ ", hex_), _(label)), key) for key, label, hex_ in profiles.COLORS]

    @staticmethod
    def _name_cell(text: str, name: str) -> Text:
        return Text(text, style=profiles.color_hex(name))

    @staticmethod
    def _color_cell(name: str) -> Text:
        key = profiles.color(name)
        labels = {k: (label, hex_) for k, label, hex_ in profiles.COLORS}
        if not key:
            return Text("—", style="dim")
        label, hex_ = labels[key]
        return Text.assemble(("■ ", hex_), _(label))

    def _show_color(self) -> None:
        """The colour select shows the selected account's colour."""
        select = self.query_one("#accounts-color", Select)
        key = profiles.color(self._selected())
        wanted = key or Select.NULL
        if select.value != wanted:
            select.value = wanted  # its Changed finds the colour already set (_set_color)

    def _set_color(self, value) -> None:
        name = self._selected()
        key = value if isinstance(value, str) else ""
        if profiles.color(name) == key:
            return
        profiles.set_color(name, key)
        self.refresh_list()

    def _selected(self) -> str:
        """The selected account's name; "" for the one ccc was started with."""
        table = self.query_one("#accounts-table", DataTable)
        if not table.row_count:
            return ""
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        return "" if key == DEFAULT_KEY else key

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id == "accounts-table":
            self._show_buttons()
            self._show_color()

    def _info(self, text: Text | str) -> None:
        self.query_one("#accounts-info", Static).update(text)

    def _make_default(self) -> None:
        name = self._selected()
        profiles.set_default(name)
        self.refresh_list()
        self._info(Text(_("New conversations use account '{name}' unless another is chosen; the existing ones keep theirs.")
                        .format(name=name) if name else
                        _("No default account: new conversations use the one ccc was started with ({folder}).")
                        .format(folder=profiles.default_config_dir()), style="green"))

    def _remove(self) -> None:
        name = self._selected()
        profile = profiles.get(name) if name else None
        if profile is None:
            return

        def answered(yes: bool) -> None:
            if yes and profiles.remove(name):
                self.refresh_list(select=DEFAULT_KEY)
                self._info(Text(_("Account '{name}' forgotten; its folder was left alone.").format(name=name), style="green"))

        # An agent / API has no folder to come back to: its command and the
        # file with its key go for good.
        question = (_("Forget '{name}'? Its command, its settings and the API key kept for it are deleted "
                      "and can't be brought back.") if profile.is_command else
                    _("Forget account '{name}'? Its folder (login, history) is left alone."))
        self.app.push_screen(ConfirmModal(_("Forget account"), question.format(name=name)), answered)

    def _login(self) -> None:
        """`claude auth login` for the selected account (`ccc profile login`): it's interactive, so ccc steps aside."""
        name = self._selected()
        label = name or _("(as ccc was started)")
        try:
            with self.app.suspend():
                print(_("Signing in to account '{name}' — ccc comes back when it's done.").format(name=label), flush=True)
                code = subprocess.run(["claude", "auth", "login"], env=profiles.env_for(name)).returncode
        except FileNotFoundError:
            self._info(Text(_("The claude command was not found."), style="red"))
            return
        except Exception as exc:  # SuspendNotSupported (textual serve)
            self._info(Text(_("Can't sign in here ({error}) — run: ccc profile login {name}").format(
                error=type(exc).__name__, name=name or "…"), style="red"))
            return
        self.refresh_list(select=name or DEFAULT_KEY)
        if code == 0:
            self._info(Text(_("Account '{name}' signed in.").format(name=label), style="green"))
        else:
            self._info(Text(_("Signing in didn't finish (exit code {code}).").format(code=code), style="yellow"))

    def _toggle_statusline(self) -> None:
        name = self._selected()
        folder = profiles.config_dir(name)
        try:
            if statusline.is_connected(folder):
                own = statusline.disconnect(folder)
                text = (_("Status line disconnected; yours is back: {command}").format(command=own) if own
                        else _("Status line disconnected."))
            else:
                own = statusline.connect(folder)
                text = (_("Status line connected — yours still shows: {command}").format(command=own) if own
                        else _("Status line connected. It takes effect in Claude Code sessions started from now on."))
        except statusline.SetupError as exc:
            self._info(Text(_("settings.json can't be changed: {error}").format(error=exc), style="red"))
            return
        self.refresh_list(select=name or DEFAULT_KEY)
        self._info(Text(text, style="green"))

    def _add_api(self) -> None:
        def added(name: str | None) -> None:
            if name:
                self.refresh_list(select=name)
                self._info(Text(_("Agent '{name}' added. Choose it when starting a conversation.").format(name=name),
                                style="green"))

        self.app.push_screen(AgentApiModal(), added)

    # --- adding -----------------------------------------------------------

    def _refresh_found(self) -> None:
        found = profiles.found_folders()
        select = self.query_one("#accounts-found", Select)
        select.set_options([(home_short(folder), str(folder)) for _name, folder in found])
        select.disabled = not found
        select.prompt = _("choose…") if found else _("nothing more found")

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        if event.checkbox.id == "accounts-switch-at-limit" and self.storage is not None:
            event.stop()
            account_switch.set_globally_allowed(self.storage, event.value)

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "accounts-color":
            event.stop()
            if event.value == event.select.value:  # not one shown for a row passed by meanwhile
                self._set_color(event.value)
            return
        if event.select.id != "accounts-found" or not isinstance(event.value, str):
            return
        event.stop()
        folder = Path(event.value)
        self.query_one("#accounts-folder", Input).value = home_short(folder)
        self.query_one("#accounts-name", Input).value = profiles.suggested_name(folder)
        self.query_one("#accounts-name", Input).focus()

    def _add(self) -> None:
        name = self.query_one("#accounts-name", Input).value
        folder = self.query_one("#accounts-folder", Input).value
        try:
            profile = profiles.add(name, folder or None)
        except profiles.ProfileError as exc:
            self._info(Text(str(exc), style="red"))
            return
        self.query_one("#accounts-name", Input).value = ""
        self.query_one("#accounts-folder", Input).value = ""
        self.refresh_list(select=profile.name)
        if profiles.has_credentials_file(profile.name) is False:
            self._info(Text(_("Account '{name}' added ({folder}) — press Sign in.")
                            .format(name=profile.name, folder=profile.config_dir), style="yellow"))
        else:
            self._info(Text(_("Account '{name}' added — choose it in the New conversation window.")
                            .format(name=profile.name), style="green"))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        handler = {"accounts-default": self._make_default, "accounts-remove": self._remove,
                   "accounts-add": self._add, "accounts-login": self._login,
                   "accounts-statusline": self._toggle_statusline,
                   "accounts-add-api": self._add_api}.get(event.button.id or "")
        if handler:
            event.stop()
            handler()


class AgentApiModal(CccModal):
    """Another agent / API as an account (`ccc profile add-api`, #226): command
    lines with {prompt} {model} {url} {session_id} {project}, environment
    variables that may use {url} {key} {model}. Dismisses with its name, else None."""

    DEFAULT_CSS = MODAL_CSS.format(cls="AgentApiModal") + """
    AgentApiModal > Container {
        width: 100;
        max-width: 95%;
        height: 90%;
    }
    AgentApiModal VerticalScroll {
        height: 1fr;
    }
    AgentApiModal .api-row {
        height: auto;
    }
    AgentApiModal .api-label {
        width: 16;
        padding-top: 1;
        text-style: bold;
    }
    AgentApiModal .api-row Input {
        width: 1fr;
    }
    AgentApiModal #api-env {
        width: 1fr;
        height: 6;
    }
    AgentApiModal .api-hint {
        color: $text-muted;
        padding-left: 16;
        margin-bottom: 1;
    }
    AgentApiModal #api-error {
        height: auto;
    }
    AgentApiModal .modal-buttons {
        height: 3;
    }
    AgentApiModal .modal-buttons Button {
        margin-right: 1;
    }
    """

    BINDINGS = [
        keymap.binding("window.save", "save", _("Save"), priority=True),
        keymap.binding("window.cancel", "cancel", _("Cancel"), priority=True),
    ]

    @staticmethod
    def _row(label: str, widget) -> Horizontal:
        return Horizontal(Static(label, classes="api-label"), widget, classes="api-row")

    def compose(self):
        box = Container(
            VerticalScroll(
                self._row(_("Name"), Input(placeholder=_("e.g. local-llm"), id="api-name")),
                self._row(_("Run"), Input(placeholder="my-agent --model {model} -p {prompt}", id="api-run")),
                Static(_("Command line of one run (required). Placeholders: {prompt} {model} {url} {session_id} {project}"),
                       classes="api-hint", markup=False),
                self._row(_("Interactive"), Input(placeholder=_("empty = Run"), id="api-interactive")),
                self._row(_("Resume"), Input(placeholder=_("empty = Run"), id="api-resume")),
                Static(_("Command lines of the interactive session and of a conversation that continues."),
                       classes="api-hint"),
                self._row(_("API address"), Input(placeholder="http://localhost:11434", id="api-url")),
                self._row(_("Model"), Input(id="api-model")),
                self._row(_("Environment"), TextArea(id="api-env")),
                Static(_("One NAME=VALUE per line; VALUE may use {url} {key} {model}."), classes="api-hint",
                       markup=False),
                self._row(_("API key"), Input(password=True, id="api-key")),
                Static(_("Only for {key} in the environment; kept in a file only you can read."), classes="api-hint",
                       markup=False),
                Static(_(profiles.API_LIMITS_NOTICE), classes="api-hint"),
                Static(id="api-error"),
            ),
            Horizontal(Button(_("Cancel"), id="api-cancel", classes="modal-cancel"),
                       Button(_("Save"), id="api-save", classes="modal-submit"), classes="modal-buttons"),
        )
        box.border_title = _("Add agent / API")
        yield box

    def on_mount(self) -> None:
        self.query_one("#api-name", Input).focus()

    def _value(self, widget_id: str) -> str:
        return self.query_one(f"#{widget_id}", Input).value.strip()

    def _env(self) -> dict[str, str]:
        env: dict[str, str] = {}
        for line in self.query_one("#api-env", TextArea).text.splitlines():
            if not line.strip():
                continue
            variable, separator, value = line.strip().partition("=")
            if not separator or not variable.strip():
                raise profiles.ProfileError(_("--env must be NAME=VALUE: {item}").format(item=line.strip()))
            env[variable.strip()] = value
        return env

    def action_save(self) -> None:
        try:
            env = self._env()
            key = self.query_one("#api-key", Input).value.strip()
            if key and not any("{key}" in value for value in env.values()):
                raise profiles.ProfileError(_("The API key is used only through {key} in the environment — add it there."))
            profile = profiles.add_command(
                self._value("api-name"), run=self._value("api-run"), interactive=self._value("api-interactive"),
                resume=self._value("api-resume"), url=self._value("api-url"), model=self._value("api-model"),
                key=key, env=env,
            )
        except profiles.ProfileError as exc:
            self.query_one("#api-error", Static).update(Text(str(exc), style="red"))
            return
        self.dismiss(profile.name)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        {"api-save": self.action_save, "api-cancel": self.action_cancel}.get(event.button.id or "", lambda: None)()
