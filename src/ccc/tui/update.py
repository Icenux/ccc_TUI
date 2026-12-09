"""The Update window: the new release on GitHub with its notes, and the
button that applies it (ccc.updates) — fetch, install, restart."""
from __future__ import annotations

from rich.text import Text
from textual import work
from textual.containers import Container, Horizontal
from textual.widgets import Button, Static

from ccc import keymap, updates
from ccc.i18n import _
from ccc.storage import Storage
from ccc.tui.layout import CccModal, MODAL_CSS


# How often the window looks whether the install it started (or found running) has ended.
INSTALL_POLL_SECONDS = 2.0


class UpdateModal(CccModal):
    DEFAULT_CSS = MODAL_CSS.format(cls="UpdateModal") + """
    UpdateModal > Container {
    }
    UpdateModal #update-info {
        margin-bottom: 1;
    }
    UpdateModal .modal-buttons {
        height: 3;
    }
    UpdateModal .modal-buttons Button {
        margin-right: 1;
    }
    """

    BINDINGS = [keymap.binding("window.cancel", "close", _("Close"))]

    def __init__(self, storage: Storage):
        super().__init__()
        self.storage = storage
        self._busy = False
        # Why it can't be updated now (updates.refusal): asked in a thread,
        # None/False until the answer is here.
        self._reason: str | None = None
        self._reason_known = False
        self._message: Text | None = None
        self._generation = 0
        # The version of the install whose end the window waits for (_follow_install); None: none.
        self._installing: str | None = None

    def compose(self):
        box = Container(
            Static(id="update-info"),
            Horizontal(
                Button(_("Update now"), id="update-apply", classes="modal-submit"),
                Button(_("Check again"), id="update-check"),
                Button(_("Close"), id="update-close", classes="modal-cancel"),
                classes="modal-buttons",
            ),
        )
        box.border_title = _("Update ccc")
        yield box

    def on_mount(self) -> None:
        self._ask_reason()
        self._show()
        self._follow_install()  # one already running when the window opens
        self.set_interval(INSTALL_POLL_SECONDS, self._follow_install)

    def _follow_install(self) -> None:
        """The install runs outside ccc and ends on its own (updates.apply only starts it): look now and then,
        and once its outcome is known show it — without this "Installing …" stayed in green until the window
        was opened again, also over an install that had failed."""
        if self._busy:
            return
        state = updates.load(self.storage)
        if state.install_running:
            self._installing = state.installing
            return
        if self._installing is None:
            return
        version, self._installing = self._installing, None
        # A failure is in the state and _show tells it (in red); the "Installing …" line goes either way.
        self._done(None if updates.install_failure(state) else Text(
            _("ccc {version} is installed.").format(version=version), style="green"))

    def _ask_reason(self) -> None:
        """updates.refusal runs git in the checkout (seconds on a slow disk):
        in a thread, the window is drawn meanwhile with Update now switched off."""
        self._generation += 1
        generation = self._generation
        self._reason, self._reason_known = None, False
        if not updates.load(self.storage).available:
            self._reason_known = True  # nothing to update: nothing to refuse
            return

        def work() -> None:
            reason = updates.refusal(self.storage)
            try:
                self.app.call_from_thread(self._set_reason, generation, reason)
            except Exception:  # the window closed meanwhile
                pass

        self.run_worker(work, thread=True, group="update-refusal", exclusive=True)

    def _set_reason(self, generation: int, reason: str | None) -> None:
        if generation != self._generation:
            return
        self._reason, self._reason_known = reason, True
        if self._installing is not None and not self._busy and not updates.load(self.storage).install_running:
            # The install ended while git was asked (a slow machine): its outcome replaces "Installing …" now —
            # shown again under it, the window said both "Installing" in green and "failed" in red.
            self._follow_install()
            return
        self._show(self._message)

    def _show(self, message: Text | None = None) -> None:
        self._message = message
        state = updates.load(self.storage)
        reason = self._reason if state.available else None
        text = Text()
        if state.error:
            text.append(_("Can't look for the update: {error}").format(error=state.error) + "\n", style="red")
        elif state.available:
            text.append(_("ccc {version} is out (installed: {installed}):").format(
                version=state.version, installed=state.installed) + "\n", style="bold")
            for line in state.notes_lines()[:updates.NOTES_LINES]:
                text.append(f"  {line}\n")
            if len(state.notes_lines()) > updates.NOTES_LINES:
                text.append("  …\n", style="dim")
        elif state.checked_at:
            text.append(_("ccc is up to date.") + "\n", style="green")
        else:
            text.append(_("Not looked yet.") + "\n", style="dim")
        if state.checked_at:
            text.append(_("Looked {when}").format(when=state.checked_at.replace("T", " ")) + "\n", style="dim")
        failure = updates.install_failure(state) if state.available else None
        if failure:
            text.append("\n" + failure + "\n", style="red")
        if reason:
            text.append("\n" + reason + "\n", style="yellow")
        if message is not None:
            text.append("\n").append_text(message)
        self.query_one("#update-info", Static).update(text)
        self.query_one("#update-apply", Button).disabled = (
            not state.available or bool(reason) or self._busy or not self._reason_known)
        self.query_one("#update-check", Button).disabled = self._busy

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        {"update-apply": self._apply, "update-check": self._check, "update-close": self.action_close}.get(
            event.button.id or "", lambda: None)()

    def _apply(self) -> None:
        self._busy = True
        self._show(Text(_("Updating…"), style="dim"))
        self._apply_worker()

    def _check(self) -> None:
        self._busy = True
        self._show(Text(_("Looking…"), style="dim"))
        self._check_worker()

    @work(thread=True, exclusive=True, group="update")
    def _apply_worker(self) -> None:
        ok, message = updates.apply(self.storage)
        self.app.call_from_thread(self._applied, ok, Text(message, style="green" if ok else "red"))

    @work(thread=True, exclusive=True, group="update")
    def _check_worker(self) -> None:
        updates.check(self.storage)
        self.app.call_from_thread(self._done, None)

    def _applied(self, ok: bool, message: Text) -> None:
        if ok:
            # Also an install that has failed already: the next look (_follow_install) replaces the message.
            self._installing = updates.load(self.storage).installing
        self._done(message)

    def _done(self, message: Text | None) -> None:
        self._busy = False
        self._ask_reason()  # what was found (or installed) may have changed it
        self._show(message)

    def action_close(self) -> None:
        self.dismiss(None)
