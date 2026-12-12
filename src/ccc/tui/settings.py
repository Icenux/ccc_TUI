"""Settings window (Ctrl+P on any screen): look of the app, Telegram and Discord
notifications, how queues continue, launch presets and the database backup —
everything `ccc config` can change, without leaving the TUI — and what
`ccc profile`, `ccc api` and `ccc hooks` set up: accounts (sign-in,
status line, agents / APIs), what the phone may do, workflow templates."""
from __future__ import annotations

from pathlib import Path

from rich.text import Text
from textual import work
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Select, SelectionList, Static, TabbedContent, TabPane

from ccc.backup import backup_now, default_backup_dir
from ccc.notify import (
    DISCORD_WEBHOOK_KEY,
    TELEGRAM_CHAT_KEY,
    TELEGRAM_TOKEN_KEY,
    is_discord_webhook,
    send_discord,
    send_telegram,
)
from ccc.analytics_archive import FOLDER_KEY as ARCHIVE_FOLDER_KEY, archive
from ccc import agent_calls, dashboard_columns, external_editor, groups, i18n, keymap, tile_resume, updates
from ccc.reviews import MODEL_KEY as REVIEW_MODEL_KEY, model_choices as review_model_choices
from ccc.i18n import N_, _
from ccc.export_paths import (
    FOLDER_KEY as EXPORT_FOLDER_KEY, SEND_CHOICES, SEND_KEY as EXPORT_SEND_KEY, default_export_folder, home_short,
)
from ccc.orchestrator import DEFAULT_CONTINUE_TEXT, RESERVE_CHOICES, RESERVE_KEY, usage_reserve
from ccc.presets import delete_preset, list_presets
from ccc.prompt_presets import MAX_PRESETS, load_prompt_presets, save_prompt_presets
from ccc.tui.accounts import AccountsPanel
from ccc.tui.devices import ApiAccessPanel, DevicesPanel
from ccc.tui.layout import CccModal, ConfirmModal, MODAL_CSS, key_names
from ccc.tui.prompt_presets import PromptPresetModal, mode_label, preset_key
from ccc.tui.workflow import WorkflowTemplatesPanel
from ccc.tui.workflows_page import WorkflowSecretsPanel

TEST_MESSAGE = N_("✅ ccc: Telegram notifications work.")
DISCORD_TEST_MESSAGE = N_("✅ ccc: Discord notifications work.")
DISCORD_PLACEHOLDER = "https://discord.com/api/webhooks/…"
# Preset prompt table: fixed columns, the prompt gets the rest of the row
# and ends in "…" when it doesn't fit — the full text is in Edit.
PRESET_COLUMNS = ((N_("Key"), 9), (N_("Mode"), 8), (N_("Name"), 16))
MIN_PROMPT_WIDTH = 10
# Tabs whose every change is saved at once: they need no Save / Cancel,
# only to say so (the footer does). The other tabs are saved by Save.
AUTO_SAVE_TABS = ("settings-tab-accounts", "settings-tab-presets", "settings-tab-connection")


def _section(title: str, *children) -> Vertical:
    box = Vertical(*children, classes="settings-section")
    box.border_title = title
    return box


def _stored(value: str | None, options: list[tuple[str, str]], default: str) -> str:
    """A stored setting if it is one of the Select's choices, else the
    default: a value this ccc doesn't know (written by another version, or
    by hand) would make Select raise — and Settings could not be opened."""
    return value if value in {choice for _label, choice in options} else default


def folder_problem(raw: str) -> str | None:
    """Why a typed export / archive folder can't be used; None when it can
    (empty = the default). ccc's window, its daemon and the API each run in
    a different working directory: a relative path would mean a different
    folder to each."""
    raw = raw.strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    if not path.is_absolute():
        return _("“{folder}” is a relative path — give the whole one (starting with / or ~).").format(folder=raw)
    if path.exists() and not path.is_dir():
        return _("“{folder}” is a file, not a folder.").format(folder=raw)
    return None


def _row(label: str, widget) -> Horizontal:
    return Horizontal(Static(label, classes="settings-label"), widget, classes="settings-row")


class SettingsModal(CccModal):
    """Changes are kept in the form until Save — except on AUTO_SAVE_TABS,
    where each change is saved at once (the footer says which). Test message and backup act
    immediately; what throws something away asks first (_ask)."""

    DEFAULT_CSS = MODAL_CSS.format(cls="SettingsModal") + """
    SettingsModal > Container {
        width: 90%;
        max-width: 110;
        height: 90%;
    }
    SettingsModal #settings-tabs {
        height: 1fr;
    }
    SettingsModal TabPane {
        padding: 1 0 0 0;
    }
    SettingsModal .settings-scroll {
        height: 1fr;
        scrollbar-gutter: stable;
    }
    SettingsModal .settings-section {
        border: round $ccc-frame;
        border-title-color: $ccc-frame;
        border-title-style: bold;
        padding: 0 1;
        margin-bottom: 1;
        height: auto;
    }
    SettingsModal .settings-row {
        height: auto;
    }
    SettingsModal .settings-label {
        width: 18;
        padding-top: 1;
        text-style: bold;
    }
    SettingsModal .settings-row Input, SettingsModal .settings-row Select {
        width: 1fr;
        margin-bottom: 0;
    }
    SettingsModal .settings-row SelectionList {
        width: 1fr;
        height: auto;
        margin-bottom: 1;
    }
    SettingsModal .settings-hint {
        color: $text-muted;
        padding-left: 18;
        margin-bottom: 1;
    }
    SettingsModal .settings-actions {
        height: 3;
        margin-bottom: 1;
    }
    SettingsModal .settings-actions Button {
        height: 3;
        margin-right: 1;
    }
    SettingsModal .settings-status {
        padding-top: 1;
    }
    SettingsModal #settings-prompt-presets {
        height: auto;
        overflow-x: hidden;
        max-height: 11;
        margin-bottom: 1;
    }
    SettingsModal #settings-prompt-presets > .datatable--cursor {
        background: $ccc-selection;
        color: white;
        text-style: bold;
    }
    SettingsModal .modal-hint {
        color: $text-muted;
        width: 1fr;
        padding-top: 1;
    }
    """

    BINDINGS = [
        keymap.binding("window.save", "save", _("Save"), priority=True),
        keymap.binding("window.cancel", "cancel", _("Cancel"), priority=True),
    ]

    def __init__(self, storage):
        super().__init__()
        self.storage = storage

    # --- layout ------------------------------------------------------------

    def compose(self):
        s = self.storage
        token_set = bool(s.get_setting(TELEGRAM_TOKEN_KEY))
        reserve = usage_reserve(s)
        reserve_values = sorted(set(RESERVE_CHOICES) | ({reserve} if reserve else set()))
        languages = [(_("Auto (system)"), "auto")] + [(name, code) for code, name in i18n.LANGUAGES]
        review_models = [(_(label) if not value else label, value or "same") for value, label in review_model_choices()]
        send_choices = [(_(label), value or "folder") for value, label in SEND_CHOICES]

        appearance = _section(
            _("Appearance"),
            _row(_("Language"), Select(
                languages, value=_stored(s.get_setting(i18n.LANGUAGE_KEY), languages, "auto"),
                allow_blank=False, id="settings-language",
            )),
            Static(_("Auto follows the system language (LANG). Saving another one restarts ccc's window."),
                   classes="settings-hint"),
        )
        editors = external_editor.installed()
        chosen = s.get_setting(external_editor.SETTING_KEY) or external_editor.AUTO
        editor_box = _section(
            _("External editor"),
            _row(_("Editor"), Select(
                [(_("Auto ($VISUAL / $EDITOR, else the first one)"), "auto")] + [(e.label, e.id) for e in editors],
                value=chosen if chosen in {e.id for e in editors} else "auto", allow_blank=False,
                id="settings-editor",
            )),
            Static(_("Ctrl+E in a text box (message, tasks, routines…) opens its text there; what you save "
                     "comes back into the box, not sent. Only editors installed here are offered.")
                   if editors else _("No editor installed here — install one (e.g. nano) to use Ctrl+E."),
                   classes="settings-hint"),
        )
        history = tile_resume.history_lines(s)
        history_choices = [(_("Off"), "off"), *[(_("{n} lines").format(n=n), str(n)) for n in tile_resume.HISTORY_CHOICES]]
        tiles_box = _section(
            _("Board: shell tiles after a restart"),
            Static(_("After the computer (or ccc's tmux) restarts, a shell tile offers what ran in it — Claude Code "
                     "or the last command (↻ in its title): {resume} runs it again, {dismiss} dismisses it. "
                     "Nothing starts by itself.").format(
                         resume=keymap.pretty(keymap.current(s)["board.resume"]),
                         dismiss=keymap.pretty(keymap.current(s)["board.dismiss_resume"])),
                   classes="settings-hint"),
            _row(_("Never offer"), Input(s.get_setting(tile_resume.SKIP_KEY) or "",
                                       placeholder=_("empty = {programs}").format(
                                           programs=", ".join(tile_resume.DEFAULT_SKIP[:6]) + ", …"),
                                       id="settings-tile-skip")),
            Static(_("Programs never offered again, separated by commas (empty: sudo, ssh, editors, pagers…). "
                     "Commands that look like they hold a password or token are never kept."),
                   classes="settings-hint"),
            _row(_("Keep the screen"), Select(
                history_choices, value=_stored(str(history) if history else "off", history_choices, "off"),
                allow_blank=False, id="settings-tile-history",
            )),
            Static(_("The last lines of each shell tile, shown again above its prompt after a restart. Kept in a "
                     "file only you can read, with passwords and tokens masked — still, output can hold secrets: "
                     "off by default."), classes="settings-hint"),
        )
        hint_choices = [(_("On"), "on"), (_("Off"), "off")]
        depth_choices = [(str(n), str(n)) for n in range(0, 6)]
        hour_choices = [(str(n), str(n)) for n in (0, 3, 5, 10, 20, 50, 100)]
        agents_box = _section(
            _("Agents driving ccc"),
            Static(_("An agent in a conversation can drive others and the board's shells from its shell "
                     "(ccc conversation, ccc tile — see Help: Agents driving ccc). A conversation it starts never "
                     "has more permissions than its own; a person in a terminal has no limits."),
                   classes="settings-hint"),
            _row(_("Tell Claude"), Select(
                hint_choices, value="on" if agent_calls.hint_on(s) else "off", allow_blank=False,
                id="settings-agent-hint")),
            Static(_("A short paragraph in Claude Code's system prompt says the commands exist (conversations "
                     "started from now on)."), classes="settings-hint"),
            _row(_("How deep"), Select(
                depth_choices, value=_stored(str(agent_calls.max_depth(s)), depth_choices, "2"), allow_blank=False,
                id="settings-agent-depth")),
            Static(_("A conversation an agent started is 1 deep; one that one started 2 … 0: agents start none."),
                   classes="settings-hint"),
            _row(_("At most an hour"), Select(
                hour_choices, value=_stored(str(agent_calls.max_per_hour(s)), hour_choices, "10"),
                allow_blank=False, id="settings-agent-per-hour")),
            Static(_("Conversations all agents together may start in an hour."), classes="settings-hint"),
        )
        local = _section(
            _("In ccc, on the desktop and over SSH"),
            Static(_("ccc keeps every notification (Notifications view, I) — also without Telegram or Discord — "
                     "and shows it in its window, on the desktop of this computer with its own sound, and in the "
                     "terminal you are logged in from over SSH."), classes="settings-hint"),
            Horizontal(
                Button(_("What and where…"), id="settings-local-categories"),
                classes="settings-actions",
            ),
        )
        telegram = _section(
            _("Telegram notifications"),
            Static(id="telegram-state", classes="settings-hint"),
            _row(_("Bot token"), Input(
                password=True,
                placeholder=_("saved — type a new one to replace it") if token_set else _("123456:ABC… from @BotFather"),
                id="settings-telegram-token",
            )),
            _row(_("Chat ID"), Input(s.get_setting(TELEGRAM_CHAT_KEY) or "", placeholder=_("e.g. 123456789"),
                                  id="settings-telegram-chat")),
            Static(
                _("Create a bot with @BotFather, send it any message, then open\n"
                  "api.telegram.org/bot<TOKEN>/getUpdates — the chat id is under \"chat\": {\"id\": …}.\n"
                  "You get a message when a queue finishes, needs you, fails or hits a usage limit."),
                classes="settings-hint",
            ),
            Horizontal(
                Button(_("Send test message"), id="settings-telegram-test"),
                Button(_("Choose messages…"), id="settings-telegram-categories"),
                Button(_("Turn off"), id="settings-telegram-off", classes="settings-danger"),
                Static("", id="telegram-test-result", classes="settings-status"),
                classes="settings-actions",
            ),
        )
        discord_set = bool(s.get_setting(DISCORD_WEBHOOK_KEY))
        discord = _section(
            _("Discord notifications"),
            Static(id="discord-state", classes="settings-hint"),
            _row(_("Webhook URL"), Input(
                password=True,
                placeholder=_("saved — paste a new one to replace it") if discord_set else DISCORD_PLACEHOLDER,
                id="settings-discord-webhook",
            )),
            Static(
                _("In Discord: channel settings → Integrations → Webhooks →\n"
                  "New Webhook → Copy Webhook URL. Same messages as Telegram;\n"
                  "use either or both. Keep the URL private — anyone who has it\n"
                  "can post to the channel."),
                classes="settings-hint",
            ),
            Horizontal(
                Button(_("Send test message"), id="settings-discord-test"),
                Button(_("Choose messages…"), id="settings-discord-categories"),
                Button(_("Turn off"), id="settings-discord-off", classes="settings-danger"),
                Static("", id="discord-test-result", classes="settings-status"),
                classes="settings-actions",
            ),
        )
        queues = _section(
            _("Queues"),
            _row(_("Continue text"), Input(s.get_setting("continue_text", DEFAULT_CONTINUE_TEXT) or DEFAULT_CONTINUE_TEXT,
                                        id="settings-continue-text")),
            Static(_("Sent by auto-continue when a conversation stopped at a usage limit."), classes="settings-hint"),
            _row(_("Usage reserve"), Select(
                [(_("Off"), "off")] + [(f"{p} %", str(p)) for p in reserve_values],
                value=str(reserve) if reserve else "off", allow_blank=False, id="settings-reserve",
            )),
            Static(_("Queued tasks wait while a usage window (5 h / weekly) is at or above this."), classes="settings-hint"),
            _row(_("Reviewer model"), Select(
                review_models, value=_stored(s.get_setting(REVIEW_MODEL_KEY), review_models, "same"),
                allow_blank=False, id="settings-review-model",
            )),
            Static(_("The model of reviews (v in Conversations). A strong one pays off: a missed bug costs more."),
                   classes="settings-hint"),
            _row(_("Groups in the list"), Select(
                [(_("By project, and your own groups"), groups.BY_PROJECT), (_("Only your own groups"), groups.OWN_ONLY)],
                value=groups.mode(s), allow_blank=False, id="settings-groups",
            )),
            Static(_("Conversations and Archive: m puts a conversation into a group of your own; the others go "
                     "under their project (git repository or folder), or under No group."), classes="settings-hint"),
        )
        dashboard = _section(
            _("Dashboard"),
            _row(_("Columns"), self._columns_list()),
            Static(_("Columns of the Dashboard table; the conversation's name is always shown."),
                   classes="settings-hint"),
        )
        self._prompt_presets = load_prompt_presets(s)
        prompt_box = _section(
            _("Preset prompts"),
            Static(_("Alt+1 … Alt+9 in a conversation: ⏎ send sends it right away, ✎ insert only puts it "
                     "into the message box at the cursor. Shown in the bar under the message box."),
                   classes="settings-hint"),
            DataTable(id="settings-prompt-presets", cursor_type="row"),
            Horizontal(
                Button(_("Add"), id="settings-prompt-add"),
                Button(_("Edit"), id="settings-prompt-edit"),
                Button(_("Delete"), id="settings-prompt-delete", classes="settings-danger"),
                Button(_("Up"), id="settings-prompt-up"),
                Button(_("Down"), id="settings-prompt-down"),
                classes="settings-actions",
            ),
        )
        presets = list_presets(s)
        preset_box = _section(
            _("New-conversation presets"),
            _row(_("Preset"), Select([(n, n) for n in sorted(presets)], prompt=_("no presets saved") if not presets else _("choose…"),
                                  id="settings-preset", disabled=not presets)),
            Static(_("Presets are saved in the New conversation window (n → Save as preset)."), classes="settings-hint"),
            Horizontal(Button(_("Delete preset"), id="settings-preset-delete", classes="settings-danger",
                              disabled=not presets), classes="settings-actions"),
        )
        changed = len(keymap.load(s))
        shortcuts = _section(
            _("Keyboard shortcuts"),
            Static(_("Every key can be changed; a key that collides with another shortcut, with Claude Code or "
                     "with the terminal is refused. Export / import them to any folder. Saved in their own window."),
                   classes="settings-hint"),
            Horizontal(Button(_("Edit shortcuts…"), id="settings-keys"),
                       Static(_("{n} changed").format(n=changed) if changed else _("all default"),
                              id="settings-keys-state", classes="settings-status"),
                       classes="settings-actions"),
        )
        exports = _section(
            _("Exports"),
            _row(_("Export folder"), Input(s.get_setting(EXPORT_FOLDER_KEY) or "",
                                        placeholder=_("empty = {folder}").format(folder=home_short(default_export_folder())),
                                        id="settings-export-folder")),
            Static(_("Exported conversations (e) go to conversations/, screenshots (Alt+S) to screenshots/\n"
                     "inside it. Empty = ccc in your documents folder (~/ccc-exports where there is none)."),
                   classes="settings-hint"),
            _row(_("After export"), Select(
                send_choices, value=_stored(s.get_setting(EXPORT_SEND_KEY), send_choices, "folder"),
                allow_blank=False, id="settings-export-send",
            )),
            Static(_("Sending puts the file on your phone when ccc runs elsewhere (server, tmux over SSH).\n"
                     "Uses the Telegram / Discord set up above."),
                   classes="settings-hint"),
        )
        archive_box = _section(
            _("Monthly analytics archive"),
            _row(_("Folder"), Input(s.get_setting(ARCHIVE_FOLDER_KEY) or "", placeholder=_("empty = off, e.g. ~/Documents/ccc_analytics"),
                                 id="settings-archive-folder")),
            Static(
                _("The current month is here in Analytics (a). When a month ends, ccc archives it into this\n"
                  "folder as Markdown notes for Obsidian (no plugins): ccc_analytics.md with all months, one\n"
                  "note per month with a calendar and charts, one per day. Empty = no archive."),
                classes="settings-hint",
            ),
            Horizontal(
                Button(_("Archive finished months now"), id="settings-archive-now"),
                Static("", id="archive-result", classes="settings-status"),
                classes="settings-actions",
            ),
        )
        update_box = _section(
            _("Updates"),
            _row(_("Look for updates"), Select(
                [(_("Yes"), "on"), (_("No"), "off")],
                value="on" if updates.check_enabled(s) else "off", allow_blank=False, id="settings-update-check",
            )),
            Static(_("Every 24 hours ccc looks for a new release on GitHub and tells you here (the {key} key), "
                     "on the phone, and in Telegram / Discord. Updating asks first.").format(
                         key=keymap.pretty(keymap.current(s)["views.update"])),
                   classes="settings-hint"),
        )
        pair_box = _section(
            _("Pair a new device"),
            Static(_("Phones signed in to the Android app's API. Pair a new one by QR code."), classes="settings-hint"),
            Horizontal(Button(_("Pair a new device"), id="devices-pair", classes="modal-submit"), classes="settings-actions"),
        )
        devices_box = _section(_("Devices"), DevicesPanel(self.storage))
        api_access_box = _section(
            _("What the phone may do"),
            Static(_("Where the Android app may start conversations and whether it may skip permission checks. "
                     "Changes here apply at once."), classes="settings-hint"),
            ApiAccessPanel(self.storage),
        )
        workflow_box = _section(_("Hook templates"), WorkflowTemplatesPanel(self.storage))
        secrets_box = _section(
            _("Workflow secrets"),
            Static(_("API keys and tokens your workflows use as {{secrets.NAME}}. Kept in a file only you can read, "
                     "never shown again. Changes here apply at once."), classes="settings-hint"),
            WorkflowSecretsPanel(),
        )
        accounts_box = _section(
            _("Claude accounts"),
            Static(_("Each account is a folder of Claude Code with its own login; a conversation runs under the "
                     "account chosen in the New conversation window. Changes here apply at once."),
                   classes="settings-hint"),
            AccountsPanel(self.storage),
        )
        data = _section(
            _("Data"),
            Static(id="data-info", classes="settings-status"),
            Static(_("Backed up automatically every day; the newest 14 copies are kept."), classes="settings-hint"),
            Horizontal(Button(_("Back up now"), id="settings-backup"), classes="settings-actions"),
        )
        with Container() as box:
            box.border_title = _("Settings")
            # One tab per kind of setting, so each is found in one place; Save applies every tab.
            with TabbedContent(id="settings-tabs"):
                for key, title, sections in (
                    ("general", N_("General"), (appearance, editor_box, dashboard, tiles_box, agents_box, shortcuts)),
                    ("accounts", N_("Accounts"), (accounts_box,)),
                    ("queues", N_("Queues"), (queues,)),
                    ("notifications", N_("Notifications"), (local, telegram, discord)),
                    ("presets", N_("Presets"), (prompt_box, preset_box, workflow_box, secrets_box)),
                    ("data", N_("Data"), (exports, archive_box, data)),
                    ("connection", N_("Connection and updates"), (pair_box, devices_box, api_access_box, update_box)),
                ):
                    with TabPane(_(title), id=f"settings-tab-{key}"):
                        yield VerticalScroll(*sections, classes="settings-scroll")
            yield Horizontal(
                Static("", id="settings-footer-hint", classes="modal-hint"),
                Button(_("Close"), id="settings-close", classes="modal-cancel"),
                Button(_("Cancel"), id="settings-cancel", classes="modal-cancel"),
                Button(_("Save"), id="settings-save", classes="modal-submit"),
                classes="modal-buttons",
            )

    def _columns_list(self) -> SelectionList:
        shown = dashboard_columns.shown(self.storage)
        return SelectionList(
            *[(_(title), column, column in shown) for column, title in dashboard_columns.COLUMNS],
            id="settings-dashboard-columns",
        )

    def on_mount(self) -> None:
        self._refresh_prompt_presets()
        self._refresh_telegram_state()
        self._refresh_discord_state()
        self._refresh_data_info()
        self._saved_form = self._form()
        self._update_footer()
        self.query_one("#settings-language", Select).focus()

    # --- what is saved by Save, and what at once ---------------------------

    def _form(self) -> tuple:
        """The values Save would store (the tabs not in AUTO_SAVE_TABS)."""
        values = [self.query_one(f"#{widget_id}").value for widget_id in (
            "settings-language", "settings-editor", "settings-groups", "settings-telegram-token",
            "settings-telegram-chat", "settings-discord-webhook", "settings-continue-text", "settings-reserve",
            "settings-review-model", "settings-export-folder", "settings-export-send", "settings-archive-folder",
            "settings-tile-skip", "settings-tile-history", "settings-agent-hint", "settings-agent-depth",
            "settings-agent-per-hour")]
        values.append(tuple(self.query_one("#settings-dashboard-columns", SelectionList).selected))
        return tuple(values)

    def _update_footer(self) -> None:
        """A tab that saves at once has just Close — unless another tab has changes Save hasn't stored yet."""
        active = self.query_one("#settings-tabs", TabbedContent).active
        auto = active in AUTO_SAVE_TABS
        unsaved = self._form() != self._saved_form
        hint = self.query_one("#settings-footer-hint", Static)
        keys = key_names(self, save="window.save", cancel="window.cancel")  # as set now, not "Ctrl+S" by heart
        if not auto:
            hint.update(_("{save} save  ·  {cancel} cancel").format(**keys))
        elif unsaved:
            hint.update(Text(_("This tab saves each change at once; other tabs have unsaved changes: "
                               "{save} save  ·  {cancel} cancel").format(**keys), style="yellow"))
        else:
            hint.update(Text(_("Changes on this tab are saved right away  ·  {cancel} close").format(**keys),
                             style="green"))
        self.query_one("#settings-close", Button).display = auto and not unsaved
        self.query_one("#settings-cancel", Button).display = not auto or unsaved
        self.query_one("#settings-save", Button).display = not auto or unsaved

    def _refresh_telegram_state(self) -> None:
        on = bool(self.storage.get_setting(TELEGRAM_TOKEN_KEY)) and bool(self.storage.get_setting(TELEGRAM_CHAT_KEY))
        text = Text(_("● on"), style="green") if on else Text(_("○ off — fill in the bot token and chat id"), style="yellow")
        self.query_one("#telegram-state", Static).update(text)

    def _refresh_data_info(self) -> None:
        backups = sorted(default_backup_dir(self.storage.db_path).glob("history-*.db"))
        last = backups[-1].name.removeprefix("history-").removesuffix(".db") if backups else _("never")
        self.query_one("#data-info", Static).update(Text.assemble(
            (_("Database  "), "bold"), self.storage.db_path, "\n",
            (_("Backups   "), "bold"), str(default_backup_dir(self.storage.db_path)), _("  (last: {date})").format(date=last),
        ))

    # --- events ------------------------------------------------------------

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        handler = {
            "settings-save": self.action_save,
            "settings-cancel": self.action_cancel,
            "settings-close": self.action_cancel,
            "settings-telegram-test": self._send_test,
            "settings-telegram-off": lambda: self._ask(
                _("Turn off Telegram"),
                _("Turn off Telegram notifications? The bot token and the chat id kept here are thrown away."),
                self._telegram_off),
            "settings-discord-test": self._send_discord_test,
            "settings-discord-off": lambda: self._ask(
                _("Turn off Discord"),
                _("Turn off Discord notifications? The webhook URL kept here is thrown away."), self._discord_off),
            "settings-telegram-categories": lambda: self._choose_messages("telegram"),
            "settings-discord-categories": lambda: self._choose_messages("discord"),
            "settings-local-categories": lambda: self._choose_messages("ccc"),
            "settings-preset-delete": self._ask_delete_preset,
            "settings-backup": self._backup,
            "settings-keys": self._edit_keys,
            "devices-pair": self._pair_device,
            "settings-archive-now": self._archive_now,
            "settings-prompt-add": self._add_prompt_preset,
            "settings-prompt-edit": self._edit_prompt_preset,
            "settings-prompt-delete": self._ask_delete_prompt_preset,
            "settings-prompt-up": lambda: self._move_prompt_preset(-1),
            "settings-prompt-down": lambda: self._move_prompt_preset(1),
        }.get(event.button.id or "")
        if handler:
            handler()

    def _ask(self, title: str, question: str, action) -> None:
        """A button that throws something away for good (they apply at once, without Save): after a yes."""
        self.app.push_screen(ConfirmModal(title, question), lambda yes: action() if yes else None)

    def _ask_delete_preset(self) -> None:
        select = self.query_one("#settings-preset", Select)
        if not isinstance(select.value, str):
            self._delete_preset()  # nothing chosen: it says so
            return
        self._ask(_("Delete preset"),
                  _("Delete the preset “{name}” of New conversation?").format(name=select.value), self._delete_preset)

    def _ask_delete_prompt_preset(self) -> None:
        index = self._selected_prompt_index()
        if index is not None:
            self._ask(_("Delete preset prompt"),
                      _("Delete the preset prompt “{name}”?").format(name=self._prompt_presets[index].name),
                      self._delete_prompt_preset)

    def _choose_messages(self, channel: str) -> None:
        from ccc.tui.notify_categories import NotifyCategoriesModal

        self.app.push_screen(NotifyCategoriesModal(self.storage, channel))

    def _pair_device(self) -> None:
        from ccc.tui.devices import PairModal

        self.app.push_screen(PairModal(self.storage), lambda name: self.query_one(DevicesPanel).paired(name))

    def _edit_keys(self) -> None:
        from ccc.tui.keys import KeysModal

        def done(_saved) -> None:
            changed = len(keymap.load(self.storage))
            self.query_one("#settings-keys-state", Static).update(
                _("{n} changed").format(n=changed) if changed else _("all default"))

        self.app.push_screen(KeysModal(self.storage), done)

    # --- preset prompts (saved at once, like the rest of their tab) --------

    def _save_prompt_presets(self, cursor: int) -> None:
        save_prompt_presets(self.storage, self._prompt_presets)
        self._refresh_prompt_presets(cursor=cursor)

    def _refresh_prompt_presets(self, cursor: int | None = None) -> None:
        table = self.query_one("#settings-prompt-presets", DataTable)
        row = table.cursor_row if cursor is None else cursor
        table.clear(columns=True)
        prompt_width = self._prompt_column_width(table)
        for label, width in PRESET_COLUMNS:
            table.add_column(_(label), width=width)
        table.add_column(_("Prompt"), width=prompt_width)
        name_width = dict(PRESET_COLUMNS)["Name"]
        keys = keymap.current(self.storage)
        for number, preset in enumerate(self._prompt_presets, start=1):
            text = preset.text.strip()
            first_line = text.splitlines()[0] if text else ""
            if "\n" in text:
                first_line += " …"
            table.add_row(preset_key(number, keys), mode_label(preset), _fit(preset.name, name_width),
                          _fit(first_line, prompt_width))
        if not self._prompt_presets:
            table.add_row("", "", Text(_("no preset prompts yet — Add one"), style="dim"), "")
        elif row is not None:
            table.move_cursor(row=max(0, min(row, len(self._prompt_presets) - 1)))
        self.query_one("#settings-prompt-add", Button).disabled = len(self._prompt_presets) >= MAX_PRESETS
        for button in ("edit", "delete", "up", "down"):
            self.query_one(f"#settings-prompt-{button}", Button).disabled = not self._prompt_presets

    @staticmethod
    def _prompt_column_width(table: DataTable) -> int:
        """What's left of the table's width after the fixed columns (each
        column also takes cell_padding on both sides)."""
        fixed = sum(width for _label, width in PRESET_COLUMNS)
        padding = 2 * table.cell_padding * (len(PRESET_COLUMNS) + 1)
        return max(MIN_PROMPT_WIDTH, table.scrollable_content_region.width - fixed - padding)

    def on_resize(self) -> None:
        # The prompt column follows the window width.
        self.call_after_refresh(self._refresh_prompt_presets)

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        # The table of the Presets tab has no width while its tab is hidden: size it once it's shown.
        event.stop()
        self._update_footer()
        if event.pane.id == "settings-tab-presets":
            self.call_after_refresh(self._refresh_prompt_presets)

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "settings-update-check":  # its tab saves at once
            self.storage.set_setting(updates.CHECK_KEY, "" if event.value == "on" else "off")

    def _selected_prompt_index(self) -> int | None:
        row = self.query_one("#settings-prompt-presets", DataTable).cursor_row
        return row if self._prompt_presets and 0 <= row < len(self._prompt_presets) else None

    def _add_prompt_preset(self) -> None:
        if len(self._prompt_presets) >= MAX_PRESETS:
            return

        def added(preset) -> None:
            if preset is not None:
                self._prompt_presets.append(preset)
                self._save_prompt_presets(len(self._prompt_presets) - 1)

        self.app.push_screen(PromptPresetModal(), added)

    def _edit_prompt_preset(self) -> None:
        index = self._selected_prompt_index()
        if index is None:
            return

        def edited(preset) -> None:
            if preset is not None:
                self._prompt_presets[index] = preset
                self._save_prompt_presets(index)

        self.app.push_screen(PromptPresetModal(self._prompt_presets[index], _("Preset prompt Alt+{n}").format(n=index + 1)), edited)

    def _delete_prompt_preset(self) -> None:
        index = self._selected_prompt_index()
        if index is not None:
            del self._prompt_presets[index]
            self._save_prompt_presets(index)

    def _move_prompt_preset(self, step: int) -> None:
        index = self._selected_prompt_index()
        if index is None or not 0 <= index + step < len(self._prompt_presets):
            return
        p = self._prompt_presets
        p[index], p[index + step] = p[index + step], p[index]
        self._save_prompt_presets(index + step)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "settings-prompt-presets":
            event.stop()
            self._edit_prompt_preset()

    def _telegram_values(self) -> tuple[str, str]:
        token = self.query_one("#settings-telegram-token", Input).value.strip() or (
            self.storage.get_setting(TELEGRAM_TOKEN_KEY) or "")
        chat = self.query_one("#settings-telegram-chat", Input).value.strip()
        return token, chat

    def _send_test(self) -> None:
        token, chat = self._telegram_values()
        result = self.query_one("#telegram-test-result", Static)
        if not token or not chat:
            result.update(Text(_("Fill in the bot token and chat id first."), style="yellow"))
            return
        result.update(Text(_("Sending…"), style="dim"))
        self._send_test_worker(token, chat)

    @work(thread=True, exclusive=True)
    def _send_test_worker(self, token: str, chat: str) -> None:
        try:
            send_telegram(token, chat, _(TEST_MESSAGE))
            text = Text(_("✓ Sent — check Telegram."), style="green")
            self.app.call_from_thread(self._telegram_works, token, chat)
        except Exception as exc:  # never show the exception text: it may contain the token
            text = Text(_("✖ Sending failed ({error}) — check the token and chat id.").format(error=type(exc).__name__), style="red")
        self.app.call_from_thread(self.query_one("#telegram-test-result", Static).update, text)

    def _telegram_works(self, token: str, chat: str) -> None:
        """The test went through: the connection is on now (kept like the
        Off button's change, not only with Save)."""
        self.storage.set_setting(TELEGRAM_TOKEN_KEY, token)
        self.storage.set_setting(TELEGRAM_CHAT_KEY, chat)
        self._refresh_telegram_state()

    # --- Discord -------------------------------------------------------------

    def _refresh_discord_state(self) -> None:
        on = is_discord_webhook(self.storage.get_setting(DISCORD_WEBHOOK_KEY) or "")
        text = Text(_("● on"), style="green") if on else Text(_("○ off — paste a channel webhook URL"), style="yellow")
        self.query_one("#discord-state", Static).update(text)

    def _discord_value(self) -> str:
        return self.query_one("#settings-discord-webhook", Input).value.strip() or (
            self.storage.get_setting(DISCORD_WEBHOOK_KEY) or "")

    def _send_discord_test(self) -> None:
        url = self._discord_value()
        result = self.query_one("#discord-test-result", Static)
        if not is_discord_webhook(url):
            result.update(Text(_("Paste a Discord webhook URL (https://discord.com/api/webhooks/…) first."), style="yellow"))
            return
        result.update(Text(_("Sending…"), style="dim"))
        self._send_discord_test_worker(url)

    @work(thread=True, exclusive=True, group="discord-test")
    def _send_discord_test_worker(self, url: str) -> None:
        try:
            send_discord(url, _(DISCORD_TEST_MESSAGE))
            text = Text(_("✓ Sent — check the Discord channel."), style="green")
            self.app.call_from_thread(self._discord_works, url)
        except Exception as exc:  # never show the exception text: it may contain the URL
            text = Text(_("✖ Sending failed ({error}) — check the webhook URL.").format(error=type(exc).__name__), style="red")
        self.app.call_from_thread(self.query_one("#discord-test-result", Static).update, text)

    def _discord_works(self, url: str) -> None:
        """The test went through: the connection is on now (kept like the
        Off button's change, not only with Save)."""
        self.storage.set_setting(DISCORD_WEBHOOK_KEY, url)
        self._refresh_discord_state()

    def _discord_off(self) -> None:
        self.storage.set_setting(DISCORD_WEBHOOK_KEY, "")
        field = self.query_one("#settings-discord-webhook", Input)
        field.value = ""
        field.placeholder = DISCORD_PLACEHOLDER
        self._refresh_discord_state()
        self.query_one("#discord-test-result", Static).update(Text(_("Discord notifications turned off."), style="dim"))

    def _telegram_off(self) -> None:
        self.storage.set_setting(TELEGRAM_TOKEN_KEY, "")
        self.storage.set_setting(TELEGRAM_CHAT_KEY, "")
        self.query_one("#settings-telegram-token", Input).value = ""
        self.query_one("#settings-telegram-token", Input).placeholder = _("123456:ABC… from @BotFather")
        self.query_one("#settings-telegram-chat", Input).value = ""
        self._refresh_telegram_state()
        self.query_one("#telegram-test-result", Static).update(Text(_("Telegram notifications turned off."), style="dim"))

    def _delete_preset(self) -> None:
        select = self.query_one("#settings-preset", Select)
        if not isinstance(select.value, str):
            self.notify(_("Choose a preset first."), severity="warning")
            return
        name = select.value
        delete_preset(self.storage, name)
        remaining = sorted(list_presets(self.storage))
        select.set_options([(n, n) for n in remaining])
        if not remaining:
            select.disabled = True
            self.query_one("#settings-preset-delete", Button).disabled = True
        self.notify(_("Preset “{name}” deleted.").format(name=name))

    def _folder_value(self, field: str) -> str:
        """The folder typed into `field` (~ expanded); "" when empty."""
        raw = self.query_one(field, Input).value.strip()
        return str(Path(raw).expanduser()) if raw else ""

    def _export_folder_value(self) -> str:
        return self._folder_value("#settings-export-folder")

    def _archive_folder_value(self) -> str:
        return self._folder_value("#settings-archive-folder")

    def _archive_now(self) -> None:
        result = self.query_one("#archive-result", Static)
        if not self._archive_folder_value():
            result.update(Text(_("Fill in a folder first."), style="yellow"))
            return
        problem = folder_problem(self.query_one("#settings-archive-folder", Input).value)
        if problem:
            result.update(Text(problem, style="yellow"))
            return
        result.update(Text(_("Archiving…"), style="dim"))
        self._archive_worker(Path(self._archive_folder_value()))

    @work(thread=True, exclusive=True, group="archive-now")
    def _archive_worker(self, folder: Path) -> None:
        """In a thread: it reads every month of the analytics and writes its files."""
        try:
            added = archive(self.storage, folder)
        except OSError as exc:
            text = Text(_("✖ Archiving failed: {error}").format(error=exc.strerror or type(exc).__name__), style="red")
        else:
            months = ", ".join(f"{y:04d}-{m:02d}" for y, m in added) or _("nothing new to archive")
            text = Text(f"✓ {months} — {folder}", style="green")
        self.app.call_from_thread(self.query_one("#archive-result", Static).update, text)

    def _backup(self) -> None:
        self._backup_worker()

    @work(thread=True, exclusive=True, group="backup")
    def _backup_worker(self) -> None:
        """In a thread: a copy of the whole database."""
        try:
            path = backup_now(self.storage.db_path, default_backup_dir(self.storage.db_path))
        except Exception as exc:
            self.app.call_from_thread(
                self.notify, _("Backup failed: {error}").format(error=type(exc).__name__), severity="error")
            return
        self.app.call_from_thread(self._backed_up, path)

    def _backed_up(self, path) -> None:
        self._refresh_data_info()
        self.notify(str(path), title=_("Backed up"))

    # --- save / cancel -----------------------------------------------------

    def action_save(self) -> None:
        s = self.storage
        webhook = self.query_one("#settings-discord-webhook", Input).value.strip()
        if webhook and not is_discord_webhook(webhook):
            self.notify(_("That isn't a Discord webhook URL (https://discord.com/api/webhooks/…)."),
                        title=_("Not saved"), severity="error")
            return
        for field in ("#settings-export-folder", "#settings-archive-folder"):
            problem = folder_problem(self.query_one(field, Input).value)
            if problem:
                self.notify(problem, title=_("Not saved"), severity="error")
                return
        editor = self.query_one("#settings-editor", Select).value
        s.set_setting(external_editor.SETTING_KEY, "" if editor == "auto" else str(editor))
        s.set_setting(groups.MODE_KEY, str(self.query_one("#settings-groups", Select).value))
        token = self.query_one("#settings-telegram-token", Input).value.strip()
        if token:
            s.set_setting(TELEGRAM_TOKEN_KEY, token)
        s.set_setting(TELEGRAM_CHAT_KEY, self.query_one("#settings-telegram-chat", Input).value.strip())
        if webhook:
            s.set_setting(DISCORD_WEBHOOK_KEY, webhook)
        continue_text = self.query_one("#settings-continue-text", Input).value.strip()
        s.set_setting("continue_text", continue_text or DEFAULT_CONTINUE_TEXT)
        reserve = self.query_one("#settings-reserve", Select).value
        s.set_setting(RESERVE_KEY, "" if reserve == "off" else str(reserve))
        review_model = self.query_one("#settings-review-model", Select).value
        s.set_setting(REVIEW_MODEL_KEY, "" if review_model == "same" else str(review_model))
        dashboard_columns.save(s, list(self.query_one("#settings-dashboard-columns", SelectionList).selected))
        s.set_setting(EXPORT_FOLDER_KEY, self._export_folder_value())
        send = self.query_one("#settings-export-send", Select).value
        s.set_setting(EXPORT_SEND_KEY, "" if send == "folder" else str(send))
        s.set_setting(ARCHIVE_FOLDER_KEY, self._archive_folder_value())
        s.set_setting(tile_resume.SKIP_KEY, ", ".join(
            part.strip() for part in self.query_one("#settings-tile-skip", Input).value.split(",") if part.strip()))
        history = str(self.query_one("#settings-tile-history", Select).value)
        s.set_setting(tile_resume.HISTORY_KEY, "" if history == "off" else history)
        if history == "off":
            tile_resume.forget_histories()
        hint = str(self.query_one("#settings-agent-hint", Select).value)
        s.set_setting(agent_calls.HINT_KEY, "" if hint == "on" else "off")
        s.set_setting(agent_calls.DEPTH_KEY, str(self.query_one("#settings-agent-depth", Select).value))
        s.set_setting(agent_calls.PER_HOUR_KEY, str(self.query_one("#settings-agent-per-hour", Select).value))
        language = str(self.query_one("#settings-language", Select).value)
        old_language = i18n.language()
        s.set_setting(i18n.LANGUAGE_KEY, "" if language == "auto" else language)
        self.notify(_("Settings saved."))
        self.dismiss(True)
        if i18n.resolve(s.get_setting(i18n.LANGUAGE_KEY)) != old_language:
            self._restart_for_language()

    def _restart_for_language(self) -> None:
        """Keys and labels are built at start: the new language needs a
        new TUI. Run as the ccc-tui service it's back a second later."""
        from ccc import instance

        if instance.inside_ccc_tmux():
            self.app.exit()
        else:
            self.app.notify(_("The language changes when you start ccc again."), timeout=8)

    def action_cancel(self) -> None:
        self.dismiss(False)


def _fit(text: str, width: int) -> Text:
    """One line, cut to width with "…" at the end."""
    cell = Text(text, no_wrap=True, overflow="ellipsis")
    cell.truncate(width, overflow="ellipsis")
    return cell
