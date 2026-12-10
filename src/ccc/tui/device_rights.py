"""The Rights window of a device (Settings → Connection and updates → Devices → Rights, #364): the admin may everything; a
restricted device only its folders, the conversations given to it and its accounts, and starts conversations
only when allowed (ccc.device_rights; `ccc api rights` does the same in the terminal)."""
from __future__ import annotations

from textual.containers import Container, Horizontal, VerticalScroll
from textual.widgets import Button, Checkbox, Input, Select, SelectionList, Static

from ccc import api_scope, device_rights, keymap, profiles
from ccc.i18n import _
from ccc.models import Device
from ccc.storage import Storage
from ccc.tui.layout import CccModal, MODAL_CSS

ADMIN, RESTRICTED = "admin", "restricted"


class RightsModal(CccModal):
    """Dismissed with True when saved."""

    DEFAULT_CSS = MODAL_CSS.format(cls="RightsModal") + """
    RightsModal > Container {
        width: 100;
        max-width: 100%;
        max-height: 100%;
    }
    RightsModal #rights-body {
        height: auto;
        max-height: 36;
    }
    RightsModal SelectionList {
        height: auto;
        max-height: 6;
        margin-bottom: 1;
    }
    RightsModal Select {
        margin-bottom: 1;
    }
    RightsModal .rights-add {
        height: auto;
    }
    RightsModal .rights-add Input {
        width: 1fr;
    }
    RightsModal #rights-hint {
        color: $ccc-text-muted;
        margin-bottom: 1;
    }
    RightsModal .modal-buttons {
        height: 3;
    }
    RightsModal .modal-buttons Button {
        margin-right: 1;
    }
    """

    BINDINGS = [keymap.binding("window.cancel", "close", _("Close")),
                keymap.binding("window.save", "save", _("Save"))]

    def __init__(self, storage: Storage, device: Device):
        super().__init__()
        self.storage = storage
        self.device = device
        self.draft = device_rights.Draft.of(device_rights.load(storage, device.id))

    def _folders(self) -> list[str]:
        """Its own folders first, then those the app may use and those of the conversations."""
        seen: dict[str, None] = {}
        for folder in [*self.draft.folders, *map(str, api_scope.allowed_folders(self.storage)),
                       *self.storage.recent_project_paths(limit=50)]:
            seen.setdefault(str(api_scope.real(folder)), None)
        return list(seen)

    def compose(self):
        draft = self.draft
        conversations = [q for q in self.storage.list_queues() if not q.archived]
        accounts = [("", _("As ccc was started"))] + [(p.name, p.name) for p in profiles.list_profiles()]
        box = Container(
            VerticalScroll(
                Select([(_("Admin — everything"), ADMIN), (_("Restricted — only what is chosen below"), RESTRICTED)],
                       value=RESTRICTED if draft.restricted else ADMIN, allow_blank=False, id="rights-role"),
                Static(_("A restricted device sees the conversations in its folders and those chosen below, and "
                         "nothing of ccc's own (settings, workflows, routines, notes, analytics, other devices). "
                         "Claude Code itself still runs as you."), id="rights-hint"),
                Static(_("Folders"), classes="modal-label"),
                SelectionList(*[(f, f, f in draft.folders) for f in self._folders()], id="rights-folders"),
                Horizontal(Input(placeholder=_("Another folder…"), id="rights-folder-input"),
                           Button(_("Add"), id="rights-folder-add"), classes="rights-add"),
                Static(_("Conversations besides those in its folders"), classes="modal-label"),
                SelectionList(*[(f"{q.name}  ·  {q.project_path}", q.id, q.id in draft.conversations)
                                for q in conversations], id="rights-conversations"),
                Static(_("Claude accounts"), classes="modal-label"),
                SelectionList(*[(label, name, name in draft.accounts) for name, label in accounts], id="rights-accounts"),
                Checkbox(_("May start conversations (in its folders, under its accounts)"), draft.can_create,
                         id="rights-create"),
                Static(id="rights-error", classes="modal-error"),
                id="rights-body",
            ),
            Horizontal(Button(_("Save"), id="rights-save", variant="primary"),
                       Button(_("Cancel"), id="rights-cancel", classes="modal-cancel"), classes="modal-buttons"),
        )
        box.border_title = _("Rights of {name}").format(name=self.device.name)
        yield box

    def on_mount(self) -> None:
        self._enable()

    def _restricted(self) -> bool:
        return self.query_one("#rights-role", Select).value == RESTRICTED

    def _enable(self) -> None:
        for selector in ("#rights-folders", "#rights-folder-input", "#rights-folder-add", "#rights-conversations",
                         "#rights-accounts", "#rights-create"):
            self.query_one(selector).disabled = not self._restricted()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "rights-role":
            self._enable()

    def _add_folder(self) -> None:
        field = self.query_one("#rights-folder-input", Input)
        raw = field.value.strip()
        if not raw:
            return
        real = api_scope.real(raw)
        if not real.is_dir():
            self.query_one("#rights-error", Static).update(_("'{path}' is not an existing directory").format(path=raw))
            return
        listed = self.query_one("#rights-folders", SelectionList)
        if str(real) not in [listed.get_option_at_index(i).value for i in range(listed.option_count)]:
            listed.add_option((str(real), str(real), True))
        else:
            listed.select(str(real))
        field.value = ""
        self.query_one("#rights-error", Static).update("")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "rights-folder-input":
            event.stop()
            self._add_folder()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        handler = {"rights-save": self.action_save, "rights-cancel": self.action_close,
                   "rights-folder-add": self._add_folder}.get(event.button.id or "")
        if handler:
            handler()

    def action_save(self) -> None:
        draft = self.draft
        draft.restricted = self._restricted()
        draft.folders = list(self.query_one("#rights-folders", SelectionList).selected)
        draft.conversations = list(self.query_one("#rights-conversations", SelectionList).selected)
        draft.accounts = list(self.query_one("#rights-accounts", SelectionList).selected)
        draft.can_create = self.query_one("#rights-create", Checkbox).value
        device_rights.save(self.storage, self.device.id, draft.rights())
        self.dismiss(True)

    def action_close(self) -> None:
        self.dismiss(False)
