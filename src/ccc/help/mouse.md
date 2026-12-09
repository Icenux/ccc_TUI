# Mouse

Everything in ccc works from the keyboard; the mouse does the same things
where reaching for it is quicker. Pick whichever suits the moment.

## In ccc's screens

| Where | Click | Double click | Right button |
|---|---|---|---|
| a row of a list (conversations, tasks, notes, workflows, …) | selects it | opens it (as `Enter`) | selects it, then the menu |
| the menu on the left | opens the view | | |
| the key bar at the bottom | presses the key | | |
| a key in a hint line under a dialog or panel (`y / Enter yes`) | presses the key | | |
| buttons, tabs, check boxes | as everywhere | | |

The **menu of the right button** lists what you can do there — the same
keys the key bar shows, then the rest of the screen's keys, each with its
key on the right, so the menu teaches them too. A key you changed in
Settings → Keyboard shortcuts (or `ccc keys`) shows as you set it. Choose
with a click, or `↑` `↓` and `Enter`, or press the item's key; `Esc` or a
click beside it closes the menu.

The right button inside a terminal ccc shows (Claude Code beside ccc) is
that program's, not ccc's.

## On a board

| Mouse | |
|---|---|
| drag the border between two tiles | resize them; the board keeps the sizes when the window changes |
| `Alt` + drag from one tile onto another | swap the two (as `Ctrl`+arrows in the layout mode) |
| click a tile's title | the keyboard into that tile |
| right button on a tile's title or border | the tile's menu |
| drag inside a tile | selects text, as before |
| right button inside a tile | the program in it (Claude Code, the shell) gets it |

The **tile's menu**: a new shell beside the tile or under it (in the
tile's folder), the tile over the whole window (`z`, again: back), swap it
with another (the layout mode), run again what ran before a restart (when
the tile offers it), take it off the board, and the board's five layouts.

In ccc's own list of boards and tiles the right button gives the menu of
that list (edit the board, take the tile off, close the tab, the layouts).

Outside a board ccc's tmux doesn't move borders or show tmux's own menus:
ccc lays its window out itself.

The mouse on a board needs tmux 3.0 or newer (tried with 3.2, 3.4 and 3.8).
