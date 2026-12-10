"""The Switch account window (A in Conversations, on the Dashboard and in a
conversation's detail, #416): moves the selected conversation to another
Claude account, with its whole history (ccc.account_switch). The daemon
does it as soon as Claude isn't working in it."""
from __future__ import annotations

from rich.text import Text
from textual.containers import Container
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from ccc import account_switch, keymap, profiles
from ccc.i18n import _
from ccc.limits import highest_use
from ccc.tui.layout import CccModal, MODAL_CSS


def _usage_text(usage) -> str:
    """5h 34 % · week 12 % (the windows Anthropic reports), else the fullest limit, else unknown."""
    if usage is None:
        return _("usage unknown")
    parts = []
    if usage.five_hour is not None:
        parts.append(_("5h {percent} %").format(percent=round(usage.five_hour.utilization_pct)))
    if usage.seven_day is not None:
        parts.append(_("week {percent} %").format(percent=round(usage.seven_day.utilization_pct)))
    if not parts and (use := highest_use(usage)) is not None:
        parts.append(_("{percent} % used").format(percent=round(use)))
    return " · ".join(parts) or _("usage unknown")


class SwitchAccountModal(CccModal):
    """Dismisses the account asked for ("" = the default one), None when closed without one."""

    DEFAULT_CSS = MODAL_CSS.format(cls="SwitchAccountModal") + """
    SwitchAccountModal OptionList {
        height: auto;
        max-height: 12;
        margin-bottom: 1;
        background: $ccc-background;
    }
    SwitchAccountModal .switch-hint {
        color: $ccc-text-muted;
        margin-bottom: 1;
    }
    """
    BINDINGS = [keymap.binding("window.cancel", "cancel", _("Cancel"))]

    def __init__(self, storage, queue_id: int):
        super().__init__()
        self.storage = storage
        self.queue_id = queue_id
        queue = storage.get_queue(queue_id)
        self.queue_name = queue.name
        self.current = queue.profile
        self.accounts = account_switch.candidates(queue.profile)
        self.usage: dict[str, object] = {}

    @staticmethod
    def _shown_name(name: str) -> str:
        return name or _("(as ccc was started)")

    def _option(self, name: str) -> Option:
        signed = profiles.has_credentials_file(name)
        width = max((len(self._shown_name(n)) for n in self.accounts), default=0)
        text = Text()
        text.append(self._shown_name(name).ljust(width), style=f"bold {profiles.color_hex(name)}".strip())
        if signed is False:
            text.append("   " + _("not signed in"), style="dim")
        else:
            text.append("   " + (_usage_text(self.usage[name]) if name in self.usage else "…"))
        return Option(text, id=name or "-", disabled=signed is False)

    def _sorted(self) -> list[str]:
        """The account with the most room first; unknown usage after the known, signed-out ones last."""
        def room(name: str) -> tuple[int, float]:
            if profiles.has_credentials_file(name) is False:
                return (2, 0.0)
            use = highest_use(self.usage.get(name))
            return (1, 0.0) if use is None else (0, use)

        return sorted(self.accounts, key=room)

    def compose(self):
        box = Container(
            Static(_("'{name}' runs under {account}. Move it, with its whole history, to:").format(
                name=self.queue_name, account=account_switch.label(self.current))),
            OptionList(*[self._option(name) for name in self.accounts], id="switch-accounts"),
            Static(_("The first message under the new account reads the whole conversation again (nothing of it "
                     "is cached there). Its MCP servers, plugins and agents are the new account's. Interactive: "
                     "its Claude Code starts again. The old account keeps its copy."), classes="switch-hint"),
            Static("", id="switch-error", classes="modal-error"),
        )
        box.border_title = _("Switch account")
        yield box

    def on_mount(self) -> None:
        listing = self.query_one(OptionList)
        if not self.accounts:
            self.query_one("#switch-error", Static).update(
                _("No other Claude account: add one in Settings → Accounts."))
        listing.focus()
        self.run_worker(self._load_usage, thread=True, exclusive=True)

    def _load_usage(self) -> None:
        from ccc.usage_api import get_pro_usage

        usage = {name: get_pro_usage(profile=name) for name in self.accounts
                 if profiles.has_credentials_file(name) is not False}
        self.app.call_from_thread(self._show_usage, usage)

    def _show_usage(self, usage: dict) -> None:
        """The limits are known (a moment after the window opened): the list in order of room, the cursor on the
        account with the most."""
        self.usage = usage
        listing = self.query_one(OptionList)
        listing.clear_options()
        listing.add_options([self._option(name) for name in self._sorted()])
        if listing.option_count and not listing.get_option_at_index(0).disabled:
            listing.highlighted = 0

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        target = "" if event.option.id == "-" else str(event.option.id)
        try:
            account_switch.request(self.storage, self.queue_id, target)
        except account_switch.SwitchError as exc:
            self.query_one("#switch-error", Static).update(str(exc))
            return
        self.app.notify(_("'{name}' moves to {account} as soon as Claude isn't working in it.").format(
            name=self.queue_name, account=account_switch.label(target)))
        self.dismiss(target)

    def action_cancel(self) -> None:
        self.dismiss(None)
