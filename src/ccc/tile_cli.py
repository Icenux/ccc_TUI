"""`ccc tile …` — a board's tiles from the shell and scripts (#412; #411 adds more: new, run, read, wait).

  list [--board B] [--json]   the tiles: id, board, number, conversation or shell, folder, the agent in a
                              shell (#410), what a shell offers to run again after a restart (#412)
  resume ID [--json]          run again what ran in shell tile ID before the restart (as Alt+R)
  dismiss ID                  dismiss that offer (as Alt+D)

Exit codes (as #411 has them for every `ccc tile` / `ccc conversation` command): 0 ok, 1 a wrong argument
(no such tile or board), 3 the tile can't do it now (nothing to resume, something runs in it)."""
from __future__ import annotations

import argparse
import json
import time

from ccc import loops_cli, managed_sessions, tile_agents, tile_resume
from ccc.i18n import _

CANT = 3


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser("tile", help=_("A board's tiles: list them, run again what ran in a shell tile"))
    sub = parser.add_subparsers(dest="tile_command", required=True)
    listing = sub.add_parser("list", help=_("Every board's tiles (or one board's)"))
    listing.add_argument("--board", default=None, help=_("the board: its id or name"))
    listing.add_argument("--json", action="store_true", help=_("as JSON (ids as numbers)"))
    resume = sub.add_parser("resume", help=_("Run again what ran in the shell tile before a restart (as Alt+R)"))
    resume.add_argument("tile", type=int, help=_("the tile's id (ccc tile list)"))
    resume.add_argument("--json", action="store_true", help=_("as JSON (ids as numbers)"))
    dismiss = sub.add_parser("dismiss", help=_("Dismiss the shell tile's offer to run it again (as Alt+D)"))
    dismiss.add_argument("tile", type=int, help=_("the tile's id (ccc tile list)"))


def _board(storage, name: str):
    boards = storage.list_boards()
    found = [b for b in boards if str(b.id) == name.strip()] or [b for b in boards if b.name == name.strip()]
    if not found:
        raise ValueError(_("ccc: no board “{name}” (ccc tile list shows them all)").format(name=name))
    return found[0]


def tiles(storage, board_name: str | None = None) -> list[dict]:
    """The tiles as `ccc tile list --json` gives them."""
    boards = [_board(storage, board_name)] if board_name else storage.list_boards()
    pids = managed_sessions.shell_pids()
    processes = tile_agents.read_processes() if pids else {}
    found = []
    for board in boards:
        for tile in storage.board_tiles(board.id):
            row = {"id": tile.id, "board": board.id, "board_name": board.name, "number": tile.position,
                   "kind": "shell" if tile.is_shell else "conversation", "folder": tile.folder,
                   "conversation": tile.queue_id, "agent": None, "resume": None}
            if tile.queue_id is not None:
                queue = storage.find_queue(tile.queue_id)
                row["folder"] = queue.project_path if queue else None
                row["conversation_name"] = queue.name if queue else None
            pid = pids.get(tile.id)
            if tile.is_shell and pid is not None:
                state = tile_agents.detect(pid, lambda t=tile.id: managed_sessions.capture_shell(t), processes)
                if state is not None:
                    row["agent"] = {"name": state.agent, "state": state.state}
            if tile.is_shell and tile.resume is not None and tile_resume.offered(tile, pid):
                row["resume"] = {"what": tile_resume.label(tile.resume, 200),
                                 "command": tile_resume.command(tile.resume, tile.folder)}
            found.append(row)
    return found


def _line(row: dict) -> str:
    if row["kind"] == "shell":
        what = "$ " + (row["folder"] or "~")
        if row["agent"]:
            what += f"  · {row['agent']['name']} {row['agent']['state']}"
        if row["resume"]:
            what += "  · ↻ " + row["resume"]["what"]
    else:
        what = f"{row.get('conversation_name') or row['conversation']}  · {row['folder'] or ''}"
    return f"{row['id']:>4}  {row['board_name'][:16]:<16} {row['number']}  {what}"


def _shell_tile(storage, tile_id: int):
    tile = storage.find_board_tile(tile_id)
    if tile is None:
        raise ValueError(_("ccc: no tile {id} (ccc tile list shows them all)").format(id=tile_id))
    return tile


@loops_cli.command_runner
def run(storage, args: argparse.Namespace, sleep=time.sleep) -> int | None:
    command = args.tile_command
    if command == "list":
        rows = tiles(storage, args.board)
        if args.json:
            print(json.dumps({"tiles": rows}, ensure_ascii=False))
        elif not rows:
            print(_("No tiles — make a board in ccc (B in Conversations)."))
        for row in rows if not args.json else []:
            print(_line(row))
        return 0
    if command == "resume":
        tile = _shell_tile(storage, args.tile)
        line = tile_resume.command(tile.resume, tile.folder) if tile.resume else None
        try:
            tile_resume.resume(storage, tile.id)
        except tile_resume.ResumeError as error:
            print(json.dumps({"tile": tile.id, "error": str(error)}, ensure_ascii=False) if args.json else str(error))
            return CANT
        print(json.dumps({"tile": tile.id, "typed": line}, ensure_ascii=False) if args.json
              else _("Typed into tile {id}: {line}").format(id=tile.id, line=line))
        return 0
    if command == "dismiss":
        tile = _shell_tile(storage, args.tile)
        if tile.resume is None:
            print(_("Tile {id} offers nothing to run again.").format(id=tile.id))
            return CANT
        tile_resume.dismiss(storage, tile.id)
        print(_("Dismissed."))
        return 0
    return None
