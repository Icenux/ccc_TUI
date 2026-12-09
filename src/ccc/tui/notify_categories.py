"""What Telegram / Discord are told (#146): one window per service with a
tick for each category of message (ccc.notify.CATEGORIES). Opened from the
service's section in Settings; saved at once with Ctrl+S. For ccc itself
(#268, ccc.local_notify) also where it shows them: its window, the desktop,
the sound, a terminal over SSH — and buttons to try them."""
from __future__ import annotations

from rich.text import Text
from textual.containers import Container, Horizontal, VerticalScroll
from textual.widgets import Button, Checkbox, Static

from ccc import keymap, local_notify
from ccc.i18n import _
from ccc.notify import CATEGORIES, category_states, set_category_states
from ccc.tui.layout import CccModal, MODAL_CSS

SERVICE_NAMES = {"telegram": "Telegram", "discord": "Discord", local_notify.CHANNEL: "ccc"}


class NotifyCategoriesModal(CccModal):
    """Dismisses with True when saved, None when cancelled."""

    DEFAULT_CSS = MODAL_CSS.format(cls="NotifyCategoriesModal") + """
    NotifyCategoriesModal > Container {
        width: 100;
        max-width: 100%;
        max-height: 100%;
        padding: 0 2;
    }
    NotifyCategoriesModal VerticalScroll {
        height: auto;
        max-height: 12;
    }
    /* One line per kind; focus is shown by the label, not a frame. */
    NotifyCategoriesModal Checkbox {
        height: 1;
        border: none;
        padding: 0;
        background: transparent;
    }
    NotifyCategoriesModal Checkbox:focus {
        border: none;
        background: $boost;
    }
    NotifyCategoriesModal .modal-hint {
        color: $text-muted;
    }
    /* Unticked: no faint X that reads as ticked; ticked: bright X. */
    NotifyCategoriesModal Checkbox > .toggle--button {
        color: $panel;
    }
    NotifyCategoriesModal Checkbox.-on > .toggle--button {
        color: $text-success;
        text-style: bold;
    }
    """

    BINDINGS = [
        keymap.binding("window.save", "save", _("Save"), priority=True),
        keymap.binding("window.cancel", "cancel", _("Cancel"), priority=True),
    ]

    def __init__(self, storage, channel: str):
        super().__init__()
        self.storage = storage
        self.channel = channel

    @property
    def local(self) -> bool:
        return self.channel == local_notify.CHANNEL

    def compose(self):
        states = category_states(self.storage, self.channel)
        rows = []
        for key, label, hint, _default in CATEGORIES:
            rows.append(Checkbox(Text.assemble((_(label), "bold"), ("  " + _(hint), "dim")), states[key],
                                 id=f"notify-{key}"))
        parts = []
        if self.local:
            parts += [
                Static(_("Where ccc shows them:"), classes="modal-label"),
                *[Checkbox(Text.assemble((_(label), "bold"), ("  " + _(hint), "dim")),
                           local_notify.switch(self.storage, key), id=f"notify-switch-{key}")
                  for key, label, hint in local_notify.SWITCHES],
                Static(_("Which messages ccc keeps (the Notifications view, I):"), classes="modal-label"),
            ]
        else:
            parts.append(Static(_("Which messages {service} gets:").format(service=SERVICE_NAMES[self.channel]),
                                classes="modal-label"))
        buttons = [Button(_("Try it"), id="notify-try"), Button(_("Play the sound"), id="notify-sound")] if self.local else []
        box = Container(
            *parts,
            VerticalScroll(*rows),
            Static(_("Each service has its own choice."), classes="modal-hint"),
            Horizontal(
                *buttons,
                Button(_("Cancel"), id="notify-cancel", classes="modal-cancel"),
                Button(_("Save"), id="notify-save", classes="modal-submit"),
                classes="modal-buttons",
            ),
        )
        box.border_title = _("Notifications in ccc") if self.local else _("{service} notifications").format(
            service=SERVICE_NAMES[self.channel])
        yield box

    def on_mount(self) -> None:
        self.query_one(Checkbox).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "notify-try":
            self._try()
        elif event.button.id == "notify-sound":
            over_ssh = local_notify.play_over_ssh()
            if not local_notify.play_sound() and not over_ssh:
                self.notify(_("No sound player here (pw-play, paplay or aplay)."), severity="warning")
        else:
            (self.action_save if event.button.id == "notify-save" else self.action_cancel)()

    def _save(self) -> None:
        set_category_states(self.storage, self.channel,
                            {key: self.query_one(f"#notify-{key}", Checkbox).value for key, *_rest in CATEGORIES})
        if self.local:
            for key, *_rest in local_notify.SWITCHES:
                local_notify.set_switch(self.storage, key, self.query_one(f"#notify-switch-{key}", Checkbox).value)

    def _try(self) -> None:
        """Saves what is ticked, then keeps a notification like any other: it shows up everywhere switched on
        within two seconds (the desktop only while the daemon runs)."""
        self._save()
        self.storage.add_notification(_("✅ ccc: notifications work."), CATEGORIES[0][0])

    def action_save(self) -> None:
        self._save()
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(None)
