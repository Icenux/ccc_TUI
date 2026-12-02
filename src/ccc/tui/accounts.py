"""Claude accounts in Settings → Accounts (ccc.profiles, #239): the list,
the default account of new conversations, forgetting one, and adding one —
first of all a folder Claude Code already uses on this computer
(~/.claude-NAME, signed in there before), so nothing has to be typed in a
terminal. Changes apply at once, like `ccc profile`."""
from __future__ import annotations

from pathlib import Path

from rich.text import Text
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, DataTable, Input, Select, Static

from ccc import profiles
from ccc.i18n import _

DEFAULT_KEY = "-default-"  # the row of the account ccc was started with (profiles.DEFAULT)


def _home_short(path: Path) -> str:
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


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

    def compose(self):
        yield DataTable(id="accounts-table", cursor_type="row", zebra_stripes=True)
        yield Horizontal(Static(_("Colour"), classes="settings-label"),
                         Select(self._color_options(), prompt=_("no colour"), id="accounts-color"),
                         classes="settings-row")
        yield Static(_("The names of the account's conversations are shown in this colour, so you see "
                       "which account each one runs under."), classes="settings-hint")
        yield Horizontal(
            Button(_("Default for new conversations ★"), id="accounts-default"),
            Button(_("Forget"), id="accounts-remove", classes="settings-danger"),
            classes="accounts-buttons",
        )
        yield Static(id="accounts-info")
        yield Static(_("Add an account"), classes="accounts-heading")
        yield Horizontal(Static(_("Found"), classes="settings-label"),
                         Select([], prompt=_("choose…"), id="accounts-found"), classes="settings-row")
        yield Static(_("Claude Code folders already on this computer (~/.claude-NAME) — signed in there, "
                       "they work right away."), classes="settings-hint")
        yield Horizontal(Static(_("Name"), classes="settings-label"),
                         Input(placeholder=_("e.g. work"), id="accounts-name"), classes="settings-row")
        yield Horizontal(Static(_("Folder"), classes="settings-label"),
                         Input(placeholder=_("empty = ~/.claude-NAME"), id="accounts-folder"), classes="settings-row")
        yield Static(_("A new folder has no login yet: sign in with ccc profile login NAME."),
                     classes="settings-hint")
        yield Horizontal(Button(_("Add account"), id="accounts-add", classes="modal-submit"),
                         classes="accounts-buttons")

    def on_mount(self) -> None:
        table = self.query_one("#accounts-table", DataTable)
        table.add_columns(_("Account"), _("Colour"), _("Folder"), _("Signed in"), _("Default"))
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
                      _home_short(profiles.default_config_dir()), "", "" if default else "★", key=DEFAULT_KEY)
        for profile in profiles.list_profiles():
            if profile.is_command:
                signed = _("agent / API")
            else:
                signed = {True: "✓", False: _("✗ not signed in"), None: "?"}[profiles.has_credentials_file(profile.name)]
            table.add_row(self._name_cell(profile.name, profile.name), self._color_cell(profile.name),
                          _home_short(profile.config_dir), signed,
                          "★" if profile.name == default else "", key=profile.name)
            keys.append(profile.name)
        if select in keys:
            table.move_cursor(row=keys.index(select))
        self._show_color()
        self._refresh_found()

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
            self.query_one("#accounts-remove", Button).disabled = not self._selected()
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
        if name and profiles.remove(name):
            self.refresh_list(select=DEFAULT_KEY)
            self._info(Text(_("Account '{name}' forgotten; its folder was left alone.").format(name=name), style="green"))

    # --- adding -----------------------------------------------------------

    def _refresh_found(self) -> None:
        found = profiles.found_folders()
        select = self.query_one("#accounts-found", Select)
        select.set_options([(_home_short(folder), str(folder)) for _name, folder in found])
        select.disabled = not found
        select.prompt = _("choose…") if found else _("nothing more found")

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
        self.query_one("#accounts-folder", Input).value = _home_short(folder)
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
            self._info(Text(_("Account '{name}' added ({folder}). Sign in: ccc profile login {name}")
                            .format(name=profile.name, folder=profile.config_dir), style="yellow"))
        else:
            self._info(Text(_("Account '{name}' added — choose it in the New conversation window.")
                            .format(name=profile.name), style="green"))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        handler = {"accounts-default": self._make_default, "accounts-remove": self._remove,
                   "accounts-add": self._add}.get(event.button.id or "")
        if handler:
            event.stop()
            handler()
