# Board

A board shows several conversations — and shells — side by side, each in
its own tile. Every tile is the real thing: the conversation's Claude Code
or a shell, exactly as in the pane beside [Conversations](conversations.md).
Press `B` in Conversations (or the **Board (B)** button); `B` or `Esc`
goes back.

A board needs ccc running in its own tmux (as usual: `ccc`, the ccc-tui
service). Elsewhere you can only create and edit boards.

## Boards and tabs

You can have as many named boards as you like (`shop`, `release`,
`night`…). A board remembers its tiles and their layout, also across a
restart of ccc.

Open boards are **tabs** above the tiles. An open board keeps running in
the background while you look at another one — a tab shows `●N` when N
of its conversations need you. Switch with `Ctrl+PgUp` / `Ctrl+PgDn` or a
click on the tab; `×` closes the tab (nothing ends: the conversations and
shells go on), `+ open a board` takes you to the list of boards.

## A conversation belongs to one board

Putting a conversation on a board **moves** it there: it is no longer
listed in Conversations. Opening it from elsewhere (the Dashboard, `Alt+N`,
search) brings up its board with the keyboard in its tile. `Del` on its
tile (or unticking it in Edit board) puts it back into Conversations;
deleting a board puts all its conversations back — nothing is deleted.
A **shell** tile has nowhere to go back to: `Del` on it closes the shell
with whatever runs in it, so ccc asks first.
Archiving a conversation takes it off its board.

## An agent in a shell tile

Start Claude Code by hand in a shell tile and its title shows what it does,
with the same marks as a conversation's:

| | |
|---|---|
| gold, turning | **working** on your prompt |
| blue `●` | **needs you**: a tool's approval, a question, the folder-trust dialog |
| green `●` | **done** while the keyboard was in another tile — until you go into this one |
| `○` | ready for a prompt |
| `?` | Claude Code runs, but its state can't be told (it is just starting) |

ccc finds Claude Code among the processes under the tile's shell, reads what
Claude Code writes about itself (its `sessions` file, of the account it runs
under) and looks at the bottom of the screen for a dialog that waits for
you. Nothing is set up or installed for it. When Claude Code ends, the tile
is a plain shell again (`$ CLI`).

### Sharper: Claude Code's hooks (optional)

```
ccc integration install claude            # the account ccc runs with
ccc integration install claude --all      # every Claude account ccc knows
ccc integration status claude
ccc integration uninstall claude
```

adds four [hooks](https://code.claude.com/docs/en/hooks) to the account's
`settings.json` — `UserPromptSubmit` (working), `PermissionRequest` (a tool
waits for your approval: needs you, the moment the dialog opens),
`Notification` for a question of an MCP server (needs you) and for waiting
idle, `Stop` (the turn ended) — and prints what it changed; your own hooks and settings stay. Each
runs `ccc tile-hook`, but only in a board's shell tile: ccc starts a tile's
shell with `CCC_TILE=<tile id>`, and anywhere else the hook is a test of
that variable and nothing more. ccc then takes the tile's last hook event
over what it reads elsewhere, while it is fresh: from the same session, at
most 30 minutes old and newer than what Claude Code last wrote about itself.

Claude Code reads hooks when it starts: start it again in a tile where it
already runs. A tile's shell started by an older ccc gets `CCC_TILE` when it
starts again: type `exit` in it and the tile starts a new shell.

## A shell tile after a restart

A shell tile survives ccc restarting, not the computer (or ccc's tmux)
restarting: then the board opens with a fresh shell in the tile's folder.
So the ccc daemon notes every 10 seconds what runs in each shell tile —
also on boards in the background and while ccc's window is closed:
Claude Code (its session and account) or the command in the foreground
(`npm run dev`, a test watcher…). A program that ended by itself leaves
nothing behind.

After a restart the tile offers it: **↻** and its name in the title, and in
**ON THE BOARD**. Nothing starts by itself:

| Key | |
|---|---|
| `Alt+R` | run it again: the shell goes to its folder and runs it; Claude Code as `claude --resume <session>` under the account it ran under |
| `Alt+D` | dismiss the offer |

Running anything else in the tile dismisses it too. The keys act only in a
tile offering something; anywhere else they are plain keys. In ccc's menu
they act on the tile selected in **ON THE BOARD**.

From a terminal or a script: `ccc tile list` shows every tile with its id
and what a shell tile offers (`--json` for scripts), `ccc tile resume ID`
runs it again, `ccc tile dismiss ID` dismisses it (exit code 3: the tile
can't do it now — nothing offered, or something runs in it).

Never offered: `sudo`, `ssh`, editors, pagers and the like (the list is in
Settings → General → *Board: shell tiles after a restart*, or
`ccc config tile-resume-skip`), very long commands and commands that look
like they hold a password or token.

**The screen** (off by default — output can hold secrets): with *Keep the
screen* on (Settings, or `ccc config tile-history 1000`) the daemon keeps
the last lines of each shell tile every 30 seconds, in a file only you can
read (`~/.local/state/ccc/tiles/`), passwords and tokens masked. A shell
started again prints them above its prompt, under a line saying when they
are from. Turning it off deletes the files; a removed tile's file goes
with it.

Only conversations that run Claude Code as an interactive CLI can go on a
board (headless ones have nothing to show). In the Android app nothing
changes: conversations on a board work there like any other.

## ccc's menu on the board

| | |
|---|---|
| **BOARDS** | every board — opened or closed, its number of tiles; `Enter` shows it |
| **ON THE BOARD** | the tiles of the board shown: number, state, name; `Enter` puts the keyboard into it, `Del` takes it off (a shell tile: after asking, as that ends the shell) |
| **LAYOUT** | the five layouts (`1`–`5` or a click) |

The tiles: **1 One** (one under another), **2 side by side**, **3 side by
side**, **2 × 2**, **Big + 2** (the first one big on the left). More tiles
than a layout's picture shows go on into new rows. At most 9 tiles on a
board; 4–6 are practical, depending on your terminal. Each tile's title row
shows its number, state, name and folder; the one you type into is marked
**⌨ typing here**.

## Edit board

`e` edits the board shown, `+` makes a new one: its name, what goes on it
and its layout. Tick conversations (grouped as in Conversations) and
shells: **CLI** in your home folder or in a conversation's folder. The
order you tick them in is the tiles' numbers. A shell runs as a session of
its own and survives ccc restarting; it ends when its tile is removed.

When a tile would be smaller than Claude Code wants (80 × 20), the window
warns you — saving still works.

## Keys on the board

They work in the tiles too (ccc binds them in its tmux):

| Key | |
|---|---|
| `Alt+1` … `Alt+9` | a preset prompt into the active tile's Claude Code (the bar under the tiles shows which: `→ name`) |
| `Alt+0` | ccc ↔ the board (the tile used last) |
| `Alt+N` | the next conversation that needs you |
| `Alt+B` | layout mode |
| `Ctrl+PgUp` / `Ctrl+PgDn` | previous / next open board |
| `Alt+R` / `Alt+D` | in a shell tile offering what ran before a restart (↻): run it again / dismiss it |

In ccc's menu: `e` edit, `+` new board, `Del` take the tile off, `x`
close the tab, `1`–`5` layout, `B` / `Esc` back to Conversations.

### Layout mode (`Alt+B`)

Outside it every key goes to Claude Code (or the shell). In it the board's
frame turns yellow and:

| Key | |
|---|---|
| `1`–`9` | the keyboard into tile N |
| arrows | the keyboard to the neighbouring tile |
| `Shift`+arrows | the tile's size |
| `Ctrl`+arrows | swap the tile with its neighbour |
| `z` | the tile alone over the whole window (again: back) |
| `Esc` / `Alt+B` | end the layout mode |

With the mouse: drag the border between two tiles to resize them, `Alt` +
drag a tile onto another to swap them, click a tile's title to type into
it, and the right button on a title gives the tile's menu (split, zoom,
swap, take off, the layouts). The board keeps the sizes and the order you
give it, also when the window changes. More in [Mouse](mouse.md).

All of these keys can be changed in Settings → Keyboard shortcuts.
