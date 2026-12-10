"""The help window (? on any screen): the user guide in ccc.help plus
every keyboard shortcut."""
from __future__ import annotations

import re

from textual.containers import Container, Horizontal, VerticalScroll
from textual.content import Content, Span
from textual.widgets import Markdown, OptionList, Static
from textual.widgets.option_list import Option

from ccc import help as help_topics
from ccc import keymap
from ccc.i18n import N_, _
from ccc.tui.layout import ATTENTION_STYLE, DONE_STYLE, ERROR_STYLE, WORKING_STYLE, CccModal, MODAL_CSS

# The conversation markers in the guide are written "blue `●`" (GitHub shows
# no colours); here the marker itself is in its colour and the word goes (#303).
MARKER_COLOURS = {
    "gold": WORKING_STYLE, "zlatá": WORKING_STYLE,
    "red": ERROR_STYLE, "červená": ERROR_STYLE,
    # ATTENTION_STYLE's colour by name is Rich's; Textual's Content needs it as hex.
    "blue": ATTENTION_STYLE.replace("dodger_blue1", "#0087ff"),
    "modrá": ATTENTION_STYLE.replace("dodger_blue1", "#0087ff"),
    "green": DONE_STYLE, "zelená": DONE_STYLE,
}
# Markers written without a colour word: their own colour, as in the list.
MARKER_OWN = {"‖": "bold magenta", "○": "dim"}
_COLOUR_WORD = re.compile(r"(?:^|(?<=\s))(" + "|".join(MARKER_COLOURS) + r") $")
_MARKER_GLYPHS = re.compile(r"^[●○‖\u2800-\u28ff]+$")


def colour_markers(content: Content) -> Content:
    """Inline code that is only a marker glyph gets the marker's colour
    (from the colour word before it, which is dropped); the turning dot
    shows one frame."""
    plain = content.plain
    removed: list[tuple[int, int]] = []
    restyled: dict[int, tuple[str, str]] = {}  # span index -> (style, new text)
    for index, span in enumerate(content.spans):
        if span.style != ".code_inline":
            continue
        glyphs = plain[span.start:span.end]
        if not _MARKER_GLYPHS.match(glyphs):
            continue
        word = _COLOUR_WORD.search(plain, 0, span.start)
        if word is not None and word.end() == span.start:
            style = MARKER_COLOURS[word.group(1)]
            removed.append((word.start(), span.start))
        elif glyphs in MARKER_OWN:
            style = MARKER_OWN[glyphs]
        else:
            continue
        restyled[index] = (style, glyphs[0])
    if not restyled:
        return content
    # Rebuild: drop the colour words, shorten the turning dot to one frame.
    cuts = sorted(removed + [(content.spans[i].start + 1, content.spans[i].end) for i in restyled])

    def shift(position: int) -> int:
        return position - sum(max(0, min(end, position) - start) for start, end in cuts)

    text = "".join(ch for pos, ch in enumerate(plain) if not any(start <= pos < end for start, end in cuts))
    spans = []
    for index, span in enumerate(content.spans):
        style = restyled[index][0] if index in restyled else span.style
        start, end = shift(span.start), shift(span.end)
        if end > start:
            spans.append(Span(start, end, style))
    return Content(text, spans=spans)


def _marker_block(block_class):
    """block_class whose text has the markers coloured; same name, so its CSS still applies."""
    def _token_to_content(self, token):
        return colour_markers(block_class._token_to_content(self, token))

    return type(block_class.__name__, (block_class,), {"_token_to_content": _token_to_content})


class HelpMarkdown(Markdown):
    """The guide: Markdown with the markers in their colours."""

    BLOCKS = {name: _marker_block(cls) for name, cls in Markdown.BLOCKS.items()}

# (section, [(ref, description)]): ref is a keymap action id (its key is
# the user's) or, for keys of lists and text fields that aren't ccc's
# bindings, the key itself. Tests check every screen's bindings are listed.
KEY_HELP: list[tuple[str, list[tuple[str, str]]]] = [
    (N_("Everywhere"), [
        ("views.dashboard", N_("Dashboard")),
        ("views.conversations", N_("Conversations")),
        ("views.archive", N_("Archive (archived conversations)")),
        ("views.sessions", N_("Live sessions")),
        ("views.analytics", N_("Analytics")),
        ("views.new_conversation", N_("New conversation")),
        ("views.help", N_("This help")),
        ("views.agents", N_("Agents: helpers Claude Code can call")),
        ("views.tasks", N_("Tasks & Routines: every waiting task, every routine")),
        ("views.notes", N_("Notes: Markdown files, shared with the Android app")),
        ("views.workflows", N_("Workflow: your automations — AI, shell, HTTP, conditions")),
        ("views.notifications", N_("Notifications: what ccc told you — in ccc, on the desktop, over SSH")),
        ("conversations.tasks", N_("Tasks editor of the selected conversation (queue, schedule, pause, auto-continue)")),
        ("views.update", N_("Update ccc — only when a new version is there")),
        ("app.settings", N_("Settings (language, Telegram, queues, presets, shortcuts, backup)")),
        ("app.screenshot", N_("Screenshot of ccc (an SVG in the export folder, see Settings)")),
        ("app.quit", N_("Close ccc (it keeps running; `ccc` opens it again)")),
        ("app.jump_waiting", N_("Open the next conversation that needs you (also from Claude Code)")),
        ("app.external_editor", N_("In a text box: write its text in an external editor (chosen in Settings), "
                                   "it comes back into the box")),
        ("screen.back", N_("Back")),
        ("window.cancel", N_("Close the window / cancel")),
    ]),
    (N_("Dashboard"), [
        ("enter", N_("Open the queue detail")),
        ("dashboard.quit", N_("Close ccc (same as Ctrl+Q)")),
        ("dashboard.archive", N_("Archive the selected conversation (asks first; a long press on a row offers Archive / Delete)")),
        ("dashboard.delete", N_("Delete the selected conversation from ccc (asks first)")),
        ("dashboard.filter", N_("Filter the table: all, running, with pending tasks, blocked (also a click on the filter row)")),
        ("screen.switch_account", N_("Move the conversation to another Claude account, with its whole history")),
    ]),
    (N_("Live sessions"), [
        ("enter", N_("Send the selected session a prompt")),
        ("sessions.refresh", N_("Reload the session list")),
        ("screen.add_prompt", N_("Add a prompt to a project's queue")),
    ]),
    (N_("Conversations"), [
        ("enter", N_("Open the conversation's Claude Code CLI (in the list) / send the message (in the box)")),
        ("screen.retry", N_("Blocked: run the failed task again / resume one paused at a limit")),
        ("conversations.approve", N_("Approve a tool call Claude is waiting on")),
        ("conversations.archive", N_("Archive (asks first; moves it to Archive, h)")),
        ("archive.delete", N_("Delete the conversation from ccc (asks first; Claude Code's transcript stays)")),
        ("conversations.focus_claude", N_("Switch between ccc and Claude Code (while it's open beside ccc)")),
        ("conversations.stop_claude",
         N_("End Claude Code of the conversation (asks first; Enter in the list or a new message starts it again)")),
        ("conversations.search", N_("Search: Conversations, Archive or everywhere")),
        ("conversations.filter", N_("Filter the list: name or folder; ! working, ? approval, x error, * new (Esc cancels)")),
        ("conversations.rename", N_("Rename the selected conversation")),
        ("screen.switch_account", N_("Move the conversation to another Claude account, with its whole history")),
        ("conversations.group", N_("Groups: put the conversation into one of your own; on a group's heading, rename / delete it")),
        ("conversations.next_group", N_("Jump to the next group's heading (Enter or a click folds / unfolds it)")),
        ("conversations.prev_group", N_("Jump to the previous group's heading")),
        ("conversations.export", N_("Export the conversation as Markdown")),
        ("conversations.subagents", N_("Subagents of the conversation: tree and timeline, prompt, steps, result (b or Esc back)")),
        ("screen.review", N_("Review its changes with a fresh reviewer (once or until it passes)")),
        ("screen.goal", N_("Goal loop: rounds of work, check and review until the goal is met")),
        ("screen.workflow", N_("Hooks: plan, approve, build, check, parallel reviews, arbiter")),
        ("ctrl+j", N_("New line in the message box (Shift+Enter where supported)")),
        ("alt+enter", N_("Send the message right away, past the queue (Ctrl+Enter where supported)")),
        ("conversations.preset1", N_("Preset prompt 1–9 (⏎ sends it, ✎ puts it into the message box; set in Settings)")),
        *[(f"conversations.preset{n}", N_("Preset prompt {n}")) for n in range(2, 10)],
    ]),
    (N_("Board (B)"), [
        ("conversations.board", N_("Board: conversations and shells side by side (in Conversations; on the board: back)")),
        ("enter", N_("BOARDS: show the board · ON THE BOARD: the keyboard into the tile")),
        ("board.edit", N_("Edit the board: name, conversations and shells on it, layout")),
        ("board.add", N_("New board")),
        ("board.remove", N_("Take the selected tile off the board (its conversation is back in Conversations)")),
        ("board.close", N_("Close the board's tab (its conversations and shells go on)")),
        ("board.preset1", N_("Layout 1–5: one, 2 side by side, 3 side by side, 2 × 2, big + 2")),
        *[(f"board.preset{n}", N_("Layout {n}")) for n in range(2, 6)],
        ("conversations.focus_claude", N_("Switch between ccc and the tile used last")),
        ("board.layout_mode", N_("Layout mode: 1–9 jump, arrows focus, Shift+arrows size, Ctrl+arrows swap, z zoom")),
        ("board.next", N_("Next open board (also from a tile)")),
        ("board.prev", N_("Previous open board (also from a tile)")),
        ("board.resume", N_("A shell tile after a restart (↻): run again what ran in it (in the tile, or the selected one)")),
        ("board.dismiss_resume", N_("A shell tile after a restart (↻): dismiss the offer")),
    ]),
    (N_("Archive"), [
        ("conversations.archive", N_("Restore the conversation")),
        ("enter", N_("Restore it and open it in Conversations")),
        ("archive.delete", N_("Delete the conversation from ccc (asks first; Claude Code's transcript stays)")),
        ("conversations.search", N_("Search: Conversations, Archive or everywhere")),
        ("conversations.filter", N_("Filter the list: name or folder; ! working, ? approval, x error, * new (Esc cancels)")),
        ("conversations.rename", N_("Rename the selected conversation")),
        ("conversations.group", N_("Groups: put the conversation into one of your own; on a group's heading, rename / delete it")),
        ("conversations.next_group", N_("Jump to the next group's heading (Enter or a click folds / unfolds it)")),
        ("conversations.prev_group", N_("Jump to the previous group's heading")),
        ("conversations.export", N_("Export the conversation as Markdown")),
        ("conversations.subagents", N_("Subagents of the conversation: tree and timeline, prompt, steps, result (b or Esc back)")),
    ]),
    (N_("Tasks editor (T)"), [
        ("tasks.add", N_("Add a task")),
        ("tasks.edit", N_("Edit the task (also Enter)")),
        ("tasks.remove", N_("Remove the task")),
        ("tasks.up", N_("Move up")),
        ("tasks.down", N_("Move down")),
        ("tasks.pause", N_("Pause / resume the queue")),
        ("tasks.auto", N_("Toggle auto-continue")),
        ("tasks.switch_account", N_("At a usage limit, move to another account: as in Settings / yes / no")),
        ("window.save", N_("Save in the task editor")),
    ]),
    (N_("Tasks & Routines (t)"), [
        ("tasks_page.add", N_("Add a task / a routine (in the table that has the cursor; Tab changes table)")),
        ("tasks_page.edit", N_("Edit it (also Enter)")),
        ("tasks_page.delete", N_("Delete it (a routine's tasks already queued stay)")),
        ("tasks_page.up", N_("Move the task up in its queue")),
        ("tasks_page.down", N_("Move the task down in its queue")),
        ("tasks_page.toggle", N_("Turn the routine on / off")),
        ("tasks_page.run", N_("Run the routine now (its next time stays)")),
        ("window.save", N_("Save in the routine editor")),
    ]),
    (N_("Notes (N)"), [
        ("notes.add", N_("Write a new note (asks for its name, then opens the editor)")),
        ("notes.edit", N_("Edit the note in the editor (also Enter)")),
        ("notes.rename", N_("Rename the note, or move it to another folder")),
        ("notes.delete", N_("Delete the note (it moves to ccc's own folder)")),
        ("notes.search", N_("Search the notes' names and text (Esc clears)")),
    ]),
    (N_("Notifications (I)"), [
        ("notifications.delete", N_("Delete the selected notification")),
        ("notifications.clear", N_("Delete every notification (asks first)")),
        ("notifications.settings", N_("What ccc keeps, and where it shows it: its window, the desktop, the sound, "
                                      "a terminal over SSH")),
    ]),
    (N_("Workflow (W)"), [
        ("workflows.add", N_("New workflow (opens the editor)")),
        ("workflows.ai", N_("Claude writes a workflow from your words, or changes the selected one (shown before saving)")),
        ("workflows.edit", N_("Edit the workflow: its triggers, inputs and nodes")),
        ("workflows.edit_json", N_("Edit the workflow as JSON in the external editor")),
        ("workflows.run", N_("Run the workflow (asks for its inputs)")),
        ("enter", N_("WORKFLOWS: to its runs · RUNS: what each node got and gave back")),
        ("workflows.stop", N_("Stop the selected run")),
        ("workflows.toggle", N_("Turn the workflow's schedule on / off")),
        ("workflows.delete", N_("Delete the workflow (its runs stay)")),
        ("workflows.import", N_("Import a workflow from a file (shows everything it does first)")),
        ("workflows.export", N_("Export the workflow as NAME.ccc-workflow.json")),
        ("workflows.install", N_("Install workflows from a git repository (shows them first, installed off)")),
        ("workflows.update", N_("Update the workflow from its git repository (shows the diff first)")),
        ("workflow_run.rerun", N_("In a run: start it again from the selected node")),
        ("workflow_run.stop", N_("In a run: stop it")),
        ("workflow_run.explain", N_("In a failed run: Claude explains why and proposes a fix")),
        ("workflow_run.approve", N_("In a run waiting at an approval: approve")),
        ("workflow_run.reject", N_("In a run waiting at an approval: reject (the node fails)")),
        ("workflows.webhook", N_("Webhook: a new token and the address to call")),
    ]),
    (N_("Agents (g)"), [
        ("agents.add", N_("Add an agent: own description or a template (name, where it is kept, preview of the file)")),
        ("agents.edit", N_("Edit the agent: description, tools, model, prompt (also Enter)")),
        ("agents.delete", N_("Delete the agent (its file moves to ccc's own folder)")),
        ("window.save", N_("Create / save the agent in its window")),
    ]),
    (N_("Review (v)"), [
        ("window.save", N_("Start the review")),
        ("window.cancel", N_("Close")),
    ]),
    (N_("Goal (G)"), [
        ("window.save", N_("Start the goal loop")),
        ("window.cancel", N_("Close")),
    ]),
    (N_("Hooks (w)"), [
        ("window.save", N_("Start the hook")),
        ("window.cancel", N_("Close")),
    ]),
    (N_("Approval window (p)"), [
        ("answer.yes", N_("Allow")),
        ("approval.always", N_("Always allow this tool in this conversation")),
        ("answer.no", N_("Deny")),
    ]),
    (N_("Confirmation (e.g. deleting)"), [
        ("answer.yes", N_("Yes")),
        ("confirm.enter", N_("Yes")),
        ("answer.no", N_("No")),
    ]),
    (N_("Analytics"), [
        ("analytics.prev", N_("Previous calendar month")),
        ("analytics.next", N_("Next calendar month")),
    ]),
    (N_("Queue detail"), [
        ("screen.add_prompt", N_("Add a prompt (this queue's path prefilled)")),
        ("screen.review", N_("Review its changes with a fresh reviewer (once or until it passes)")),
        ("screen.goal", N_("Goal loop: rounds of work, check and review until the goal is met")),
        ("screen.workflow", N_("Hooks: plan, approve, build, check, parallel reviews, arbiter")),
        ("screen.retry", N_("Blocked: run the failed task again / resume one paused at a limit")),
        ("screen.switch_account", N_("Move the conversation to another Claude account, with its whole history")),
    ]),
    (N_("Preset prompt editor (Settings → Add / Edit)"), [
        ("window.save", N_("Save")),
        ("window.cancel", N_("Cancel")),
    ]),
    (N_("Settings (Ctrl+P)"), [
        ("window.save", N_("Save")),
        ("window.cancel", N_("Cancel (nothing is saved)")),
    ]),
    (N_("New conversation (n)"), [
        ("window.complete", N_("Complete the folder path (Enter only confirms it)")),
        ("window.tree_open", N_("Open the folder in the disk tree")),
        ("window.tree_back", N_("Close the folder; at the top of the tree, one level up")),
        ("window.start", N_("Start the conversation (also the Start button, or Enter in the name)")),
        ("window.save", N_("Save the options as a preset")),
        ("window.cancel", N_("Cancel")),
    ]),
]


def section_of(action_id: str) -> str:
    """The help section an action is listed in first (untranslated)."""
    for section, entries in KEY_HELP:
        if any(ref == action_id for ref, _description in entries):
            return section
    return ""


def pretty_key(ref: str, keys: dict[str, str] | None = None) -> str:
    """The key of a KEY_HELP ref: an action's (the user's `keys`, default
    keys without them) or the fixed key itself."""
    if ref in keymap.BY_ID:
        return keymap.pretty((keys or keymap.defaults())[ref])
    return keymap.pretty(ref)


def keys_markdown(keys: dict[str, str] | None = None) -> str:
    """KEY_HELP as the "Keyboard shortcuts" help topic, with the user's
    `keys` (help/keys.md is this with the defaults, kept in sync by a
    test)."""
    lines = [
        "# " + _("Keyboard shortcuts"),
        "",
        _("Keys without Ctrl or Alt don't work while you're typing in a text field;\n"
          "Ctrl and Alt keys work everywhere. The bar at the bottom of the window\n"
          "lists the keys of the screen you're on — click one to press it."),
        "",
        _("Every shortcut can be changed in Settings → Keyboard shortcuts (or with\n"
          "`ccc keys`); ccc checks the new key is free. The other pages of this guide\n"
          "name the default keys."),
    ]
    for section, entries in KEY_HELP:
        lines += ["", f"## {_(section)}", "", "| " + _("Key") + " | |", "|---|---|"]
        lines += [f"| `{pretty_key(ref, keys)}` | {_(description).replace('{n}', ref[-1]).replace('|', '\\|')} |"
                  for ref, description in entries]
    return "\n".join(lines) + "\n"


class HelpScreen(CccModal):
    """The user guide (ccc.help): topics on the left, the selected one on
    the right. Opens on the topic of the screen you came from."""

    DEFAULT_CSS = MODAL_CSS.format(cls="HelpScreen") + """
    HelpScreen > Container {
        width: 95%;
        max-width: 140;
        height: 95%;
        padding: 0 1;
    }
    HelpScreen Horizontal {
        height: 1fr;
    }
    HelpScreen #help-topics {
        width: 34;
        height: 1fr;
        border: none;
        padding: 0;
    }
    HelpScreen #help-scroll {
        width: 1fr;
        height: 1fr;
        padding: 0 1 0 2;
    }
    HelpScreen #help-text {
        margin: 0;
    }
    /* No empty rows where nothing is (#303): one blank row above a heading
       (Textual: two), none under it. */
    HelpScreen MarkdownHeader {
        margin: 1 0 0 0;
    }
    HelpScreen MarkdownH1 {
        margin: 0 0 1 0;
    }
    HelpScreen #help-keys {
        height: 2;
        border-top: solid $ccc-line;
        color: $ccc-text-muted;
    }
    """

    BINDINGS = [keymap.binding("window.cancel", "close", _("Close")), keymap.binding("views.help", "close", _("Close"))]

    def __init__(self, topic: str = "getting-started"):
        super().__init__()
        slugs = [slug for slug, _title in help_topics.TOPICS]
        self.topic = topic if topic in slugs else slugs[0]

    def compose(self):
        topics = OptionList(*[Option(_(title), id=slug) for slug, title in help_topics.TOPICS], id="help-topics")
        box = Container(
            Horizontal(
                topics,
                VerticalScroll(HelpMarkdown(id="help-text", open_links=False), id="help-scroll"),
            ),
            Static(_("↑↓ topic  ·  Tab text / topics  ·  Esc close"), id="help-keys"),
        )
        box.border_title = _("Help")
        yield box

    def on_mount(self) -> None:
        topics = self.query_one("#help-topics", OptionList)
        topics.highlighted = topics.get_option_index(self.topic)
        topics.focus()
        self.show_topic(self.topic)

    def show_topic(self, slug: str) -> None:
        self.topic = slug
        storage = getattr(self.app, "storage", None)
        keys = keymap.current(storage) if storage is not None else None
        text = keys_markdown(keys) if slug == "keys" else help_topics.for_terminal(help_topics.read(slug))
        self.query_one("#help-text", Markdown).update(text)
        self.query_one("#help-scroll", VerticalScroll).scroll_home(animate=False)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option.id and event.option.id != self.topic:
            self.show_topic(event.option.id)

    def on_markdown_link_clicked(self, event: Markdown.LinkClicked) -> None:
        # Links between topics are "tasks.md"; anything else goes to the browser.
        slug = event.href.split("#")[0].removesuffix(".md")
        topics = self.query_one("#help-topics", OptionList)
        if event.href.split("#")[0].endswith(".md") and slug in dict(help_topics.TOPICS):
            topics.highlighted = topics.get_option_index(slug)
        elif event.href.startswith(("http://", "https://")):
            self.app.open_url(event.href)

    def action_close(self) -> None:
        self.dismiss()
