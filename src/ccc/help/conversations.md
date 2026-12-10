# Conversations

Conversations (`c`) is where you work with Claude. On the left is the list
of your conversations, on the right the selected one. Move in the list
with `↑` `↓` — the right side follows at once.

![Conversations](../../../docs/screenshots/conversations.png)

## The list

Each conversation shows a marker in front of its name and `·N` behind it
when N tasks wait in its [queue](tasks.md):

| Marker | Meaning |
|---|---|
| gold `⣾⣷⣯⣟⡿⢿⣻⣽` (turning) | Claude is working |
| `‖` | waiting for a usage-limit reset, or paused |
| red `●` | stopped on an error — needs you |
| blue `●` | Claude is waiting for you to [approve a tool call](approvals.md) |
| green `●` | finished — a new reply you haven't looked at yet |
| `○` | idle, and you have already looked at its last reply |

With no conversation at all, the right side says **NO CONVERSATION** —
press `N` to start one.

## Groups

The list is split into **groups** under foldable headings —
`▾ shop (3) · ●1 ⣾2`: the name, how many conversations it holds and what
they're doing (the markers above, counted). A conversation goes under its
**project** — the git repository it works in (a [worktree](new-conversation.md)
under its repository), or its folder outside git; two projects with the
same name show their parent folder too (`work/app`, `home/app`).

| Key | |
|---|---|
| `Enter` or a click on a heading | fold / unfold the group — a folded one still counts what its conversations are doing |
| `Ctrl+↓` / `Ctrl+↑` | jump to the next / previous heading (around the end) |
| `m` on a conversation | put it into a **group of your own** — pick one or type a new name; *none of its own* takes it back to its project |
| `m` on your own group's heading | rename it (to an existing group's name: they merge) or delete it (it asks first) — no conversation is deleted, they go back to their projects |

Your own groups come first, then the projects, both by name. Folded
headings stay folded (also after restarting ccc); opening a conversation
that is in a folded group (`Alt+N`, search) unfolds it. The filter (`f`)
shows every group unfolded. In Settings → Queues, *Groups in the list*
can be set to *Only your own groups*: the other conversations are then
under *No group*, and without any group of your own the list is flat.
The [Archive](archive.md) is grouped the same way. The keys can be
changed in Settings → Keyboard shortcuts.

## Filtering the list

With dozens of conversations, `f` opens a filter above the list. Type
and the list narrows to conversations whose **name or folder** contains
what you typed — case and diacritics don't matter (`prilis` finds
*Příliš*); several words must all match.

Markers at the start filter by **state** — each a word of its own,
combined with text as you like (`? api`, `!? api`, `x`):

| Marker | Shows |
|---|---|
| `!` | Claude is working |
| `?` | waiting for your approval |
| `x` | stopped on an error |
| `*` | a new reply you haven't seen |

Several markers show any of those states. `Enter` opens the first result,
`Esc` cancels the filter. While it's on, the list's title says so
(`Queues · filter: api`); when nothing fits, the list says *Nothing
matches*. The filter stays while the list refreshes, until you cancel it
or leave the view; the conversation you opened from it stays listed even
when it stops matching (a `*` one is no longer new once you look at it).
The key can be changed in Settings → Keyboard shortcuts. It works the
same in the [Archive](archive.md).

## Claude Code beside ccc

A conversation started with `N` runs the **real Claude Code** — the same
as typing `claude` in a terminal, with every feature: slash commands,
tool approvals, `Shift+Tab`, `Esc Esc`, history, images. ccc shows it to
the right of its menu:

| Key | |
|---|---|
| `Enter` on a conversation | open its Claude Code and put the keyboard there |
| `Alt+0` | switch the keyboard between ccc and Claude (or click where you want to type) |
| `Alt+N` | open the next conversation that needs you, here in the pane (also from Claude Code) |
| select with the mouse | copies to your clipboard (also over SSH and in Termux); the selection stays shown until you type or click |
| `Ctrl+Shift+C` / `Ctrl+Shift+V` | copy the selection / paste the last copy |

Under Claude a bar shows your [preset prompts](settings.md) — click one
to use it. `Alt+0` is also in ccc's bar at the bottom. Claude's pane stays
while its conversation is open; `Ctrl+X` ends Claude Code.

**Your changes in Claude Code stay.** What you set inside the
conversation with Claude Code's own commands wins over what the
conversation was started with and over ccc's defaults — also when ccc
starts its Claude Code again (after a restart of ccc, a usage limit, a
crash): the model from `/model`, Remote Control switched on or off with
`/remote-control`, and MCP servers you switched off in `/mcp` (ccc doesn't
start them for that folder either).

**What needs you** — a tool approval waiting, an error, paused at a usage
limit, a finished run you haven't seen — is marked in the list; ccc writes
nothing of it into Claude's pane. `Alt+N` (also from Claude Code) opens
the most urgent one.

Good to know:

- Claude keeps running when you switch to another conversation or screen,
  close ccc (`Ctrl+Q`) or close the pane. The daemon keeps it alive in the
  background and starts it again with its history if it dies.
- Tasks from the [queue](tasks.md) are pasted into Claude whenever it's
  idle, as if you typed them.
- On a narrow window (under 100 columns, e.g. a phone) Claude takes the
  whole window; `Alt+0` gets you back to ccc.
- Every such conversation keeps a Claude Code process in memory —
  [archive](archive.md) (`x`) the ones you're done with.

## Subagents

Claude Code hands work to subagents. The **Subagents** button above *New conversation* (or `b`) shows what they did instead of Claude Code: the button counts them (`Subagents 6 · 1 running`), and `b` or `Esc` brings Claude Code back. The Archive has the same button.

![Subagents](../../../docs/screenshots/subagents.png)

- The top half is a **tree with a timeline**: the conversation itself on top, its subagents under it (each with its kind, e.g. `Explore · Find the tests`), a subagent's own subagents under that one, a bar for when each worked (bars that overlap ran at the same time), its state (`✓` done, `✗` failed or cut off, `●` running), how long it took and its tokens. The clock times are over the timeline, a thin line down from each; the timeline takes all the width the window has.
- The bottom half is the selected one: who started it, when, how long, model, tools and tokens, and the **Prompt** it was given, its **Steps** (tool, argument, time since its start, duration, an error such as `Exit code 1`) and its **Result**. `Tab` switches between the three; `Enter` on a step that started another subagent jumps to it.
- It is **live**: a running subagent grows its bar and gets new steps while you watch.
- `↑` `↓` move, `←` `→` fold and unfold a subagent's own subagents (on the conversation's row: all of them), `+` `−` zoom the timeline.

ccc stores nothing for this: it reads Claude Code's own transcripts (the subagents' files beside the conversation's). The [Android app's API](android-api.md) serves the same.

## Headless conversations

Conversations that share a folder show a ⚠ line: their headless tasks
take turns, see [Git](git.md#several-conversations-in-one-folder).

Prompts queued with `+` (Live sessions, queue detail) or `ccc add` run
**headless**: the daemon runs `claude -p` for each task, without a
terminal. For these ccc shows the transcript itself:

- Claude's replies are rendered as Markdown; a tool call is a collapsed
  `▸ ⚙ Tool: …` line — `Enter` or a click shows its input and result.
- The **message box** under the transcript adds a message to the end of
  the queue: `Enter` sends, `Ctrl+J` starts a new line, `Ctrl+E` opens
  the text in your [external editor](settings.md#external-editor).
  `Alt+1` … `Alt+9` send or insert a [preset prompt](settings.md).
- `@` in the box mentions a file — see *Mentioning files* below.
- The line above the box says what's going on: *Ready*, *Next task at
  23:00*, *Waiting for usage limit reset until 14:30*,
  *✖ Blocked: … — press r to retry*, …
- A task that can't reach Claude's servers — no network yet after waking
  from hibernation, Wi-Fi gone, the API briefly down — is not an error to
  you: it goes back to its place and runs again by itself, in 30 seconds,
  then less often (*Next task at …*); a task Claude had started on is
  resumed, not repeated. Only when the connection stays down for about an
  hour does it stop on the error (`r` to try again).
- A headless run can't stop and ask you to approve a tool, so its
  permission mode is chosen up front — see
  [Approving tool calls](approvals.md).

## The header

At the top: the conversation's name, project folder and Claude Code
options, whether auto-continue is on, and for a
[remote-control](remote-control.md) conversation the link for your phone.

## Mentioning files

To point Claude at a file, type `@` in the message box (or in a
[task](tasks.md)): a list of the conversation's files opens above the
box. Typing narrows it — the text in the file name first, then anywhere
in the path, then its letters in order (`@lgn` finds `login.py`).
`↑` `↓` pick, `Tab` or `Enter` inserts the path as Claude Code knows it,
relative to the conversation's folder: `@src/app/login.py`. `Esc` closes
the list and the `@` stays a plain character; so does an `@` inside a
word (`me@example.com`).

The files come from `git ls-files` (tracked and new, not ignored) where
Claude may run commands anyway (*Bypass permissions*); elsewhere
ccc walks the folder without running anything — up to 20,000 files,
skipping `.git`, `node_modules`, `.venv`, `build` and the like. The list
is read in the background and kept for 30 seconds, so a big repository
doesn't slow typing down.

## Other keys

| Key | |
|---|---|
| `T` | the [task queue](tasks.md) of this conversation |
| `r` | stopped on an error: run the failed task again; paused at a limit: carry on — see [Usage limits](limits.md) |
| `p` | [approve a tool call](approvals.md) Claude is waiting on |
| `x` | [archive](archive.md) the conversation |
| `A` | move the conversation to another Claude account, with its whole history — see [Usage limits](limits.md#moving-to-another-account) |
| `Del` | delete the conversation from ccc (asks first; Claude Code's transcript stays) |
| `/` | search — in Conversations, the Archive or everywhere (you choose in the window; it starts where you are); messages, Claude's replies and the tools it ran; `Enter` on a hit opens it |
| `f` | filter the list by name, folder and state (see *Filtering the list*) |
| `m` | put the conversation into a group / rename or delete the group (see *Groups*) |
| `e` | export the conversation as Markdown (to `conversations/` in the export folder, see [Settings](settings.md)) |
| `N` | [start a new conversation](new-conversation.md) |
