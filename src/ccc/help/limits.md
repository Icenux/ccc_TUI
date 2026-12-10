# Usage limits & blocked queues

Your Claude subscription has usage limits. Which ones — a **5-hour**
window, a **weekly** one, one per model — depends on the plan (Pro, Max, …)
and Anthropic may change them. ccc does not assume any: it reads the
limits Anthropic reports for the account — which exist, which apply now,
how full they are, when they reset, and whether usage credits carry the
account on past them — and plans around those, so queued work never fails
just because a limit ran out. The numbers are the same as in
[Analytics](analytics.md).

Every [account](settings.md) has its own limits: a conversation waits only
for the limits of the account it runs under, never for another one's.

## When a limit runs out

- Before ccc sends a task it checks your usage. While a window is used
  up it doesn't even start; it waits for that window's reset.
- If Claude hits the limit in the middle of a task, ccc waits for the
  reset, then continues. If the task had already reached Claude, ccc sends
  a short *continue* message instead of repeating the whole task (the
  text is in [Settings](settings.md)).
- Waiting survives restarts: the reset time is stored.

What happens after the reset depends on the conversation's
**auto-continue** switch (on by default; set it when
[starting a conversation](new-conversation.md) or with `o` in the
[task queue](tasks.md)):

| Auto-continue | Status | After the reset |
|---|---|---|
| on | `waiting_retry` `‖` | carries on by itself |
| off | `paused_limit` `‖` | waits for you: press `r` (or send a message) |

## Moving to another account

With more than one [Claude account](settings.md) on this computer, a
conversation doesn't have to wait: it can go on under another account,
with its whole history.

- **By hand:** `A` in [Conversations](conversations.md), on the
  [Dashboard](dashboard.md) or in a conversation's detail. The window
  lists your other Claude accounts with how full their limits are, the
  one with the most room first. Choose one with `Enter`.
- **By itself at a limit:** in [Settings](settings.md) → Accounts, tick
  *At a usage limit, move the conversation to another account with room
  left*. A conversation may say otherwise for itself: *as in Settings /
  yes / no* when [starting it](new-conversation.md), or `s` in its
  [task queue](tasks.md). At a limit (or above your usage reserve) ccc
  then moves it to the signed-in Claude account that is least used and
  it goes on there. With no account that has room, it waits as above.

What a move does:

- ccc copies the conversation's session (its transcript, tool results,
  subagents and the points `/rewind` goes back to) into the new
  account's folder and continues it there with `--resume`. The old
  account keeps its copy; nothing is deleted.
- An interactive conversation's Claude Code starts again under the new
  account. While Claude is working in it, the move waits until it's done.
- A conversation that waited for the old account's limit goes on at once.
- The first message under the new account reads the whole conversation
  again (nothing of it is cached there yet), so a long conversation
  costs that account more at first.
- MCP servers, plugins and agents are those of the new account (each
  account has its own).
- The conversation stays under the new account; ccc doesn't move it back
  when the old account's limit resets.

Only conversations of Claude Code move: an agent / API that is not Claude
Code keeps its own history. A [notification](notifications.md) says each
move, and workflows can react to it (`account.switched`, see
[Workflow](workflow.md)). From the shell: `ccc conversation account`,
`ccc conversation auto-switch` and `ccc profile auto-switch`
([command line](command-line.md)).

## Usage reserve

Want to keep part of your limit for yourself? Set a **usage reserve** in
[Settings](settings.md) (Off, or 50–95 %). With a reserve of 80 %, queued
tasks don't start while the 5-hour or weekly window is at 80 % or more;
they continue after that window resets. A task already running finishes.
Analytics shows the current setting.

## Blocked on an error

A queue stops — `✖` and status `blocked_error` — when a task fails for a
real reason: Claude Code ended with an error, a tool failed, the
conversation's Claude Code session disappeared. ccc never retries such a
task by itself, so it can't loop and burn your limit.

How you find out:

- `✖` in front of the conversation in Conversations and on the Dashboard,
  and the red *blocked* count in the Dashboard overview;
- the line under the conversation: *✖ Blocked: (the error) — press r to
  retry*;
- a red **Retry blocked queue (r)** button on the left in Conversations
  and the queue detail;
- a message on Telegram / Discord, if you set them up
  ([Settings](settings.md)).

What to do: look at the error (Conversations, or the last error in the
queue detail — `Enter` on the Dashboard), fix the cause, then press `r`.
**`r` runs the task that failed again**, before the rest of the queue.

To drop the failed task instead: pause the queue (`T`, `p`), press `r`,
delete the task in the queue (`Delete`) and resume it (`p`).
