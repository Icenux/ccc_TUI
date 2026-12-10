# Keyboard shortcuts

Keys without Ctrl or Alt don't work while you're typing in a text field;
Ctrl and Alt keys work everywhere. The bar at the bottom of the window
lists the keys of the screen you're on — click one to press it.

Every shortcut can be changed in Settings → Keyboard shortcuts (or with
`ccc keys`); ccc checks the new key is free. The other pages of this guide
name the default keys.

## Everywhere

| Key | |
|---|---|
| `d` | Dashboard |
| `c` | Conversations |
| `h` | Archive (archived conversations) |
| `s` | Live sessions |
| `a` | Analytics |
| `N` | New conversation |
| `?` | This help |
| `g` | Agents: helpers Claude Code can call |
| `t` | Tasks & Routines: every waiting task, every routine |
| `n` | Notes: Markdown files, shared with the Android app |
| `W` | Workflow: your automations — AI, shell, HTTP, conditions |
| `I` | Notifications: what ccc told you — in ccc, on the desktop, over SSH |
| `T` | Tasks editor of the selected conversation (queue, schedule, pause, auto-continue) |
| `U` | Update ccc — only when a new version is there |
| `Ctrl+P` | Settings (language, Telegram, queues, presets, shortcuts, backup) |
| `Alt+S` | Screenshot of ccc (an SVG in the export folder, see Settings) |
| `Ctrl+Q` | Close ccc (it keeps running; `ccc` opens it again) |
| `Alt+N` | Open the next conversation that needs you (also from Claude Code) |
| `Ctrl+E` | In a text box: write its text in an external editor (chosen in Settings), it comes back into the box |
| `Esc` | Back |
| `Esc` | Close the window / cancel |

## Dashboard

| Key | |
|---|---|
| `Enter` | Open the queue detail |
| `q` | Close ccc (same as Ctrl+Q) |
| `x` | Archive the selected conversation (asks first; a long press on a row offers Archive / Delete) |
| `Del` | Delete the selected conversation from ccc (asks first) |
| `/` | Filter the table: all, running, with pending tasks, blocked (also a click on the filter row) |
| `A` | Move the conversation to another Claude account, with its whole history |

## Live sessions

| Key | |
|---|---|
| `Enter` | Send the selected session a prompt |
| `r` | Reload the session list |
| `+` | Add a prompt to a project's queue |

## Conversations

| Key | |
|---|---|
| `Enter` | Open the conversation's Claude Code CLI (in the list) / send the message (in the box) |
| `r` | Blocked: run the failed task again / resume one paused at a limit |
| `p` | Approve a tool call Claude is waiting on |
| `x` | Archive (asks first; moves it to Archive, h) |
| `Del` | Delete the conversation from ccc (asks first; Claude Code's transcript stays) |
| `Alt+0` | Switch between ccc and Claude Code (while it's open beside ccc) |
| `Ctrl+X` | End Claude Code of the conversation (asks first; Enter in the list or a new message starts it again) |
| `/` | Search: Conversations, Archive or everywhere |
| `f` | Filter the list: name or folder; ! working, ? approval, x error, * new (Esc cancels) |
| `F2` | Rename the selected conversation |
| `A` | Move the conversation to another Claude account, with its whole history |
| `m` | Groups: put the conversation into one of your own; on a group's heading, rename / delete it |
| `Ctrl+↓` | Jump to the next group's heading (Enter or a click folds / unfolds it) |
| `Ctrl+↑` | Jump to the previous group's heading |
| `e` | Export the conversation as Markdown |
| `b` | Subagents of the conversation: tree and timeline, prompt, steps, result (b or Esc back) |
| `v` | Review its changes with a fresh reviewer (once or until it passes) |
| `G` | Goal loop: rounds of work, check and review until the goal is met |
| `w` | Hooks: plan, approve, build, check, parallel reviews, arbiter |
| `Ctrl+J` | New line in the message box (Shift+Enter where supported) |
| `Alt+Enter` | Send the message right away, past the queue (Ctrl+Enter where supported) |
| `Alt+1` | Preset prompt 1–9 (⏎ sends it, ✎ puts it into the message box; set in Settings) |
| `Alt+2` | Preset prompt 2 |
| `Alt+3` | Preset prompt 3 |
| `Alt+4` | Preset prompt 4 |
| `Alt+5` | Preset prompt 5 |
| `Alt+6` | Preset prompt 6 |
| `Alt+7` | Preset prompt 7 |
| `Alt+8` | Preset prompt 8 |
| `Alt+9` | Preset prompt 9 |

## Board (B)

| Key | |
|---|---|
| `B` | Board: conversations and shells side by side (in Conversations; on the board: back) |
| `Enter` | BOARDS: show the board · ON THE BOARD: the keyboard into the tile |
| `e` | Edit the board: name, conversations and shells on it, layout |
| `+` | New board |
| `Del` | Take the selected tile off the board (its conversation is back in Conversations) |
| `x` | Close the board's tab (its conversations and shells go on) |
| `1` | Layout 1–5: one, 2 side by side, 3 side by side, 2 × 2, big + 2 |
| `2` | Layout 2 |
| `3` | Layout 3 |
| `4` | Layout 4 |
| `5` | Layout 5 |
| `Alt+0` | Switch between ccc and the tile used last |
| `Alt+B` | Layout mode: 1–9 jump, arrows focus, Shift+arrows size, Ctrl+arrows swap, z zoom |
| `Ctrl+PgDn` | Next open board (also from a tile) |
| `Ctrl+PgUp` | Previous open board (also from a tile) |
| `Alt+R` | A shell tile after a restart (↻): run again what ran in it (in the tile, or the selected one) |
| `Alt+D` | A shell tile after a restart (↻): dismiss the offer |

## Archive

| Key | |
|---|---|
| `x` | Restore the conversation |
| `Enter` | Restore it and open it in Conversations |
| `Del` | Delete the conversation from ccc (asks first; Claude Code's transcript stays) |
| `/` | Search: Conversations, Archive or everywhere |
| `f` | Filter the list: name or folder; ! working, ? approval, x error, * new (Esc cancels) |
| `F2` | Rename the selected conversation |
| `m` | Groups: put the conversation into one of your own; on a group's heading, rename / delete it |
| `Ctrl+↓` | Jump to the next group's heading (Enter or a click folds / unfolds it) |
| `Ctrl+↑` | Jump to the previous group's heading |
| `e` | Export the conversation as Markdown |
| `b` | Subagents of the conversation: tree and timeline, prompt, steps, result (b or Esc back) |

## Tasks editor (T)

| Key | |
|---|---|
| `a` | Add a task |
| `e` | Edit the task (also Enter) |
| `Del` | Remove the task |
| `Ctrl+↑` | Move up |
| `Ctrl+↓` | Move down |
| `p` | Pause / resume the queue |
| `o` | Toggle auto-continue |
| `s` | At a usage limit, move to another account: as in Settings / yes / no |
| `Ctrl+S` | Save in the task editor |

## Tasks & Routines (t)

| Key | |
|---|---|
| `+` | Add a task / a routine (in the table that has the cursor; Tab changes table) |
| `e` | Edit it (also Enter) |
| `Del` | Delete it (a routine's tasks already queued stay) |
| `Ctrl+↑` | Move the task up in its queue |
| `Ctrl+↓` | Move the task down in its queue |
| `Space` | Turn the routine on / off |
| `r` | Run the routine now (its next time stays) |
| `Ctrl+S` | Save in the routine editor |

## Notes (N)

| Key | |
|---|---|
| `+` | Write a new note (asks for its name, then opens the editor) |
| `e` | Edit the note in the editor (also Enter) |
| `r` | Rename the note, or move it to another folder |
| `Del` | Delete the note (it moves to ccc's own folder) |
| `/` | Search the notes' names and text (Esc clears) |

## Notifications (I)

| Key | |
|---|---|
| `Del` | Delete the selected notification |
| `x` | Delete every notification (asks first) |
| `e` | What ccc keeps, and where it shows it: its window, the desktop, the sound, a terminal over SSH |

## Workflow (W)

| Key | |
|---|---|
| `+` | New workflow (opens the editor) |
| `A` | Claude writes a workflow from your words, or changes the selected one (shown before saving) |
| `e` | Edit the workflow: its triggers, inputs and nodes |
| `E` | Edit the workflow as JSON in the external editor |
| `r` | Run the workflow (asks for its inputs) |
| `Enter` | WORKFLOWS: to its runs · RUNS: what each node got and gave back |
| `x` | Stop the selected run |
| `Space` | Turn the workflow's schedule on / off |
| `Del` | Delete the workflow (its runs stay) |
| `i` | Import a workflow from a file (shows everything it does first) |
| `o` | Export the workflow as NAME.ccc-workflow.json |
| `f` | Install workflows from a git repository (shows them first, installed off) |
| `F` | Update the workflow from its git repository (shows the diff first) |
| `r` | In a run: start it again from the selected node |
| `x` | In a run: stop it |
| `a` | In a failed run: Claude explains why and proposes a fix |
| `p` | In a run waiting at an approval: approve |
| `d` | In a run waiting at an approval: reject (the node fails) |
| `u` | Webhook: a new token and the address to call |

## Agents (g)

| Key | |
|---|---|
| `+` | Add an agent: own description or a template (name, where it is kept, preview of the file) |
| `e` | Edit the agent: description, tools, model, prompt (also Enter) |
| `Del` | Delete the agent (its file moves to ccc's own folder) |
| `Ctrl+S` | Create / save the agent in its window |

## Review (v)

| Key | |
|---|---|
| `Ctrl+S` | Start the review |
| `Esc` | Close |

## Goal (G)

| Key | |
|---|---|
| `Ctrl+S` | Start the goal loop |
| `Esc` | Close |

## Hooks (w)

| Key | |
|---|---|
| `Ctrl+S` | Start the hook |
| `Esc` | Close |

## Approval window (p)

| Key | |
|---|---|
| `y` | Allow |
| `a` | Always allow this tool in this conversation |
| `n` | Deny |

## Confirmation (e.g. deleting)

| Key | |
|---|---|
| `y` | Yes |
| `Enter` | Yes |
| `n` | No |

## Analytics

| Key | |
|---|---|
| `←` | Previous calendar month |
| `→` | Next calendar month |

## Queue detail

| Key | |
|---|---|
| `+` | Add a prompt (this queue's path prefilled) |
| `v` | Review its changes with a fresh reviewer (once or until it passes) |
| `G` | Goal loop: rounds of work, check and review until the goal is met |
| `w` | Hooks: plan, approve, build, check, parallel reviews, arbiter |
| `r` | Blocked: run the failed task again / resume one paused at a limit |
| `A` | Move the conversation to another Claude account, with its whole history |

## Preset prompt editor (Settings → Add / Edit)

| Key | |
|---|---|
| `Ctrl+S` | Save |
| `Esc` | Cancel |

## Settings (Ctrl+P)

| Key | |
|---|---|
| `Ctrl+S` | Save |
| `Esc` | Cancel (nothing is saved) |

## New conversation (n)

| Key | |
|---|---|
| `Tab` | Complete the folder path (Enter only confirms it) |
| `→` | Open the folder in the disk tree |
| `←` | Close the folder; at the top of the tree, one level up |
| `Ctrl+Enter` | Start the conversation (also the Start button, or Enter in the name) |
| `Ctrl+S` | Save the options as a preset |
| `Esc` | Cancel |
