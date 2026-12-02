"""`python -m ccc.board_cli --db DB COMMAND …` — what a board's keys run in
ccc's tmux (board_tmux.key_bindings, run-shell): they need the database or
more than one tmux command, so they can't be plain tmux bindings.

  focus                     from ccc into the tile used last (Alt+0)
  preset N --pane P         preset prompt N into tile P's Claude Code (Alt+N)
  switch STEP               the next (1) / previous (-1) open board (Ctrl+PgDn / PgUp)
  layout-mode on|off        the layout mode (Alt+B)
  jump N                    the keyboard into tile N (layout mode: 1–9)
  swap left|right|up|down   swap the active tile with its neighbour (layout mode: Ctrl+arrows)
  relayout BOARD            lay the board out again (the window changed size)"""
from __future__ import annotations

import argparse
import sys

from ccc import board_tmux, keymap
from ccc.i18n import _
from ccc.storage import Storage


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ccc.board_cli")
    parser.add_argument("--db", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("focus")
    preset = sub.add_parser("preset")
    preset.add_argument("number", type=int)
    preset.add_argument("--pane", required=True)
    preset.add_argument("--client", default=None)
    switch = sub.add_parser("switch")
    switch.add_argument("step", type=int)
    mode = sub.add_parser("layout-mode")
    mode.add_argument("state", choices=("on", "off"))
    jump = sub.add_parser("jump")
    jump.add_argument("number", type=int)
    swap = sub.add_parser("swap")
    swap.add_argument("direction", choices=("left", "right", "up", "down"))
    relayout = sub.add_parser("relayout")
    relayout.add_argument("board", type=int)
    return parser


def run(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    if args.command == "focus":  # Alt+0: as fast as it gets — no database
        board_id = board_tmux.shown_board()
        if board_id is not None:
            board_tmux.focus_tile(board_id)
        return 0
    storage = Storage(args.db)
    if args.command == "relayout":
        board_tmux.relayout(storage, args.board)
        return 0
    board_id = board_tmux.shown_board()
    if board_id is None:
        return 0
    window = board_tmux.board_windows().get(board_id)
    if args.command == "preset":
        from ccc.cli_input import apply_preset

        queue_id = board_tmux.pane_queue(args.pane)
        if queue_id is None:
            board_tmux.tell(args.client, _("Preset prompts go into Claude Code — this tile is a shell."))
            return 1
        error = apply_preset(storage, queue_id, args.number)
        if error:
            board_tmux.tell(args.client, error)
            return 1
    elif args.command == "switch":
        target = board_tmux.neighbour(storage, args.step)
        if target is not None and target != board_id:
            board_tmux.show(storage, target, args.db, keymap.current(storage))
    elif args.command == "layout-mode":
        board_tmux.set_layout_mode(args.state == "on", window)
        if args.state == "off":
            board_tmux.capture(storage, board_id)
    elif args.command == "jump" and window is not None:
        board_tmux.focus_tile(board_id, number=args.number)
    elif args.command == "swap" and window is not None:
        if board_tmux.swap(window, args.direction):
            board_tmux.capture(storage, board_id)
    return 0


def main() -> None:
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
