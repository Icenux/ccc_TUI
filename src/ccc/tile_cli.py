"""`ccc tile …` — a board's tiles from the shell and scripts, by a person or by another agent (#411, #412).

  list [--board B] [--json]                  the tiles: id, board, number, conversation or shell, folder, the
                                             agent in a shell (#410), what a shell offers again (#412)
  new --board B --folder F [--json]          a new shell tile
  run ID CMD [--force] [--json]              type a command into the shell tile and press Enter
  read ID [--lines N] [--json]               the tile's last N lines (wrapped lines joined)
  wait-output ID --regex R [--after-line L]  until the tile's text matches
  wait ID --until idle|blocked|done|any      the state of the agent in the tile (a conversation's: its own)
  resume ID [--json]                         run again what ran in shell tile ID before the restart (as Alt+R)
  dismiss ID                                 dismiss that offer (as Alt+D)

Exit codes (agent_calls): 0 ok, 1 a wrong argument (no such tile or board), 2 timeout, 3 the tile can't do it
now (nothing to resume, something runs in it, no agent in it, its shell is gone), 4 not allowed."""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from ccc import agent_calls, board_layout, folder_browse, managed_sessions, tile_agents, tile_resume
from ccc.agent_calls import CANT, OK, TIMEOUT, WRONG
from ccc.i18n import _

POLL_SECONDS = 0.5
READ_LINES = 50
MATCH_LINES = 200


def add_parser(subparsers) -> None:
    from ccc.conversation_cli import UNTIL

    parser = subparsers.add_parser(
        "tile", help=_("A board's tiles: list, new, run, read, wait for output, run again after a restart"))
    sub = parser.add_subparsers(dest="tile_command", required=True)
    as_json = {"action": "store_true", "help": _("as JSON (ids as numbers)")}
    tile_id = {"type": int, "help": _("the tile's id (ccc tile list)")}
    timeout = {"type": float, "default": None, "help": _("give up after this many seconds (exit code 2)")}

    listing = sub.add_parser("list", help=_("Every board's tiles (or one board's)"))
    listing.add_argument("--board", default=None, help=_("the board: its id or name"))
    listing.add_argument("--json", **as_json)

    new = sub.add_parser("new", help=_("A new shell tile on a board"))
    new.add_argument("--board", required=True, help=_("the board: its id or name"))
    new.add_argument("--folder", required=True, help=_("the folder its shell starts in"))
    new.add_argument("--json", **as_json)

    run = sub.add_parser("run", help=_("Type a command into the shell tile and press Enter"))
    run.add_argument("tile", **tile_id)
    run.add_argument("cmd", metavar="CMD")
    run.add_argument("--force", action="store_true", help=_("even when a program runs in it (typed into that program)"))
    run.add_argument("--json", **as_json)

    read = sub.add_parser("read", help=_("The tile's last lines, as plain text"))
    read.add_argument("tile", **tile_id)
    read.add_argument("--lines", type=int, default=READ_LINES, help=_("how many (default {n})").format(n=READ_LINES))
    read.add_argument("--json", **as_json)

    output = sub.add_parser("wait-output", help=_("Wait until the tile's text matches a regular expression"))
    output.add_argument("tile", **tile_id)
    output.add_argument("--regex", required=True, help=_("a Python regular expression"))
    output.add_argument("--after-line", type=int, default=None,
                        help=_("look only from this line on (the line `ccc tile run` gave)"))
    output.add_argument("--timeout", **timeout)
    output.add_argument("--json", **as_json)

    wait = sub.add_parser("wait", help=_("Wait until the agent in the tile is in a state"))
    wait.add_argument("tile", **tile_id)
    wait.add_argument("--until", choices=UNTIL, required=True,
                      help=_("idle: not working; done: finished some work; blocked: waits for you; any: not working "
                             "for whatever reason"))
    wait.add_argument("--timeout", **timeout)
    wait.add_argument("--json", **as_json)

    resume = sub.add_parser("resume", help=_("Run again what ran in the shell tile before a restart (as Alt+R)"))
    resume.add_argument("tile", **tile_id)
    resume.add_argument("--json", **as_json)
    dismiss = sub.add_parser("dismiss", help=_("Dismiss the shell tile's offer to run it again (as Alt+D)"))
    dismiss.add_argument("tile", **tile_id)


def find_board(storage, name: str):
    boards = storage.list_boards()
    found = [b for b in boards if str(b.id) == name.strip()] or [b for b in boards if b.name == name.strip()]
    if not found:
        raise ValueError(_("ccc: no board “{name}” (ccc tile list shows them all)").format(name=name))
    return found[0]


def add_tile(storage, board, queue_id: int | None = None, folder: str | None = None):
    """Put a conversation (or a shell in `folder`) on the board as its last tile; the open board shows it."""
    from ccc import board_tmux

    kept = [(t.id, t.queue_id, t.folder) for t in storage.board_tiles(board.id)]
    if len(kept) >= board_layout.MAX_TILES:
        raise ValueError(_("ccc: the board “{name}” is full ({n} tiles)").format(name=board.name,
                                                                                 n=board_layout.MAX_TILES))
    before = {t[0] for t in kept}
    saved = storage.set_board_tiles(board.id, [*kept, (None, queue_id, folder)])
    tile = next(t for t in saved if t.id not in before)
    board_tmux.sync(storage, board.id)  # its window, when the board is open (also from outside ccc's tmux)
    return tile


def tiles(storage, board_name: str | None = None) -> list[dict]:
    """The tiles as `ccc tile list --json` gives them."""
    boards = [find_board(storage, board_name)] if board_name else storage.list_boards()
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
                state = tile_agents.detect(pid, lambda t=tile.id: managed_sessions.capture_shell(t), processes,
                                           tile_id=tile.id)
                if state is not None:
                    row["agent"] = {"name": state.agent, "state": state.state}
            if tile.is_shell and tile.resume is not None and tile_resume.offered(tile, pid):
                row["resume"] = {"what": tile_resume.label(tile.resume, 200),
                                 "command": tile_resume.command(tile.resume, tile.folder)}
            found.append(row)
    return found


def _line(row: dict) -> str:
    if row["kind"] == "shell":
        what = "$ " + folder_browse.short(row["folder"] or "~")
        if row["agent"]:
            what += f"  · {row['agent']['name']} {row['agent']['state']}"
        if row["resume"]:
            what += "  · ↻ " + row["resume"]["what"]
    else:
        what = f"{row.get('conversation_name') or row['conversation']}  · {folder_browse.short(row['folder'] or '')}"
    return f"{row['id']:>4}  {row['board_name'][:16]:<16} {row['number']}  {what}"


def _tile(storage, tile_id: int):
    tile = storage.find_board_tile(tile_id)
    if tile is None:
        raise ValueError(_("ccc: no tile {id} (ccc tile list shows them all)").format(id=tile_id))
    return tile


def _shell_tile(storage, tile_id: int):
    tile = _tile(storage, tile_id)
    if not tile.is_shell:
        raise ValueError(_("ccc: tile {id} is a conversation's — use ccc conversation send {queue}").format(
            id=tile.id, queue=tile.queue_id))
    return tile


def _target(tile) -> str:
    return managed_sessions.shell_exact(tile.id) if tile.is_shell else managed_sessions.exact(tile.queue_id)


def _lines(text: str) -> list[str]:
    lines = text.splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def _print(args, data: dict, text: str) -> None:
    print(json.dumps(data, ensure_ascii=False) if getattr(args, "json", False) else text)


def _agent_state(tile) -> str | None:
    """The state of the agent in a shell tile as `ccc conversation` names them; None without one."""
    from ccc import conversation_cli

    pid = managed_sessions.shell_pids().get(tile.id)
    found = tile_agents.detect(pid, lambda: managed_sessions.capture_shell(tile.id), tile_id=tile.id) \
        if pid is not None else None
    if found is None:
        return None
    return {tile_agents.WORKING: conversation_cli.WORKING, tile_agents.BLOCKED: conversation_cli.BLOCKED}.get(
        found.state, conversation_cli.IDLE)


def _wait_agent(storage, args, tile, sleep, clock) -> int:
    from ccc import conversation_cli as conv

    if not tile.is_shell:
        code, now = conv.wait_for_state(storage, tile.queue_id, args.until, sleep, clock, args.timeout)
        _print(args, {"tile": tile.id, "state": now, "timeout": code == TIMEOUT}, now)
        return code
    deadline = None if args.timeout is None else clock() + args.timeout
    seen_working = False
    while True:
        now = _agent_state(tile)
        if now is None:
            _print(args, {"tile": tile.id, "state": None, "error": _("no agent runs in the tile")},
                   _("No agent runs in tile {id}.").format(id=tile.id))
            return CANT
        seen_working = seen_working or now == conv.WORKING
        code = None
        if now != conv.WORKING:
            if args.until == "any" or (args.until == "blocked" and now == conv.BLOCKED):
                code = OK
            elif now == conv.BLOCKED:
                code = CANT
            elif args.until == "idle" or (args.until == "done" and seen_working):
                code = OK
        if code is None and deadline is not None and clock() >= deadline:
            code = TIMEOUT
        if code is not None:
            _print(args, {"tile": tile.id, "state": now, "timeout": code == TIMEOUT}, now)
            return code
        sleep(1.0)


def _wait_output(storage, args, tile, sleep, clock) -> int:
    try:
        pattern = re.compile(args.regex, re.MULTILINE)
    except re.error as error:
        raise ValueError(_("ccc: not a regular expression: {error}").format(error=error)) from None
    deadline = None if args.timeout is None else clock() + args.timeout
    while True:
        if tile.is_shell and not managed_sessions.shell_running(tile.id):
            _print(args, {"tile": tile.id, "error": _("its shell isn't running")},
                   _("Tile {id}: its shell isn't running.").format(id=tile.id))
            return CANT
        text = "\n".join(_lines(managed_sessions.capture_text(_target(tile), MATCH_LINES, args.after_line)))
        match = pattern.search(text)
        if match:
            start = text.rfind("\n", 0, match.start()) + 1
            end = text.find("\n", match.end())
            line = text[start:end if end >= 0 else None]
            _print(args, {"tile": tile.id, "match": match.group(0), "line": line}, line)
            return OK
        if deadline is not None and clock() >= deadline:
            _print(args, {"tile": tile.id, "match": None, "timeout": True},
                   _("Tile {id}: no match in time.").format(id=tile.id))
            return TIMEOUT
        sleep(POLL_SECONDS)


def _run(storage, args, tile) -> int:
    if not managed_sessions.ensure_shell(tile.id, tile.folder or "~"):
        _print(args, {"tile": tile.id, "error": _("its shell isn't running")},
               _("Tile {id}: its shell isn't running.").format(id=tile.id))
        return CANT
    pid = managed_sessions.shell_pids().get(tile.id)
    busy = tile_resume.foreground(pid) if pid is not None else None
    if busy is not None and not args.force:
        _print(args, {"tile": tile.id, "error": _("something runs in the tile already")},
               _("Something runs in tile {id} already (--force types into it).").format(id=tile.id))
        return CANT
    line = managed_sessions.line_position(managed_sessions.shell_exact(tile.id))
    if not managed_sessions.type_in_shell(tile.id, args.cmd):
        raise ValueError(_("ccc: typing into tile {id} failed").format(id=tile.id))
    _print(args, {"tile": tile.id, "line": line},
           _("Typed into tile {id} (its output from line {line}: wait-output --after-line {line}).").format(
               id=tile.id, line=line))
    return OK


def run(storage, args: argparse.Namespace, sleep=time.sleep, clock=time.monotonic, caller=None) -> int:
    from ccc.conversation_cli import runner

    return runner(_command)(storage, args, sleep, clock, caller)


def _command(storage, args, sleep, clock, caller) -> int:
    command = args.tile_command
    if command == "list":
        rows = tiles(storage, args.board)
        if args.json:
            print(json.dumps({"tiles": rows}, ensure_ascii=False))
        elif not rows:
            print(_("No tiles — make a board in ccc (B in Conversations)."))
        for row in rows if not args.json else []:
            print(_line(row))
        return OK
    if command == "new":
        folder = Path(args.folder).expanduser().resolve()
        if not folder.is_dir():
            raise ValueError(_("'{path}' is not an existing directory").format(path=folder))
        tile = add_tile(storage, find_board(storage, args.board), folder=str(folder))
        managed_sessions.ensure_shell(tile.id, str(folder))
        agent_calls.record(storage, caller, "tile new", tile_id=tile.id, detail=str(folder))
        _print(args, {"tile": tile.id, "board": tile.board_id, "number": tile.position},
               _("New shell tile {id} (number {number}).").format(id=tile.id, number=tile.position))
        return OK
    tile = _tile(storage, args.tile)
    if command == "run":
        tile = _shell_tile(storage, args.tile)
        agent_calls.record(storage, caller, "tile run", tile_id=tile.id, detail=args.cmd)
        return _run(storage, args, tile)
    if command == "read":
        lines = _lines(managed_sessions.capture_text(_target(tile), max(args.lines, 0)))[-max(args.lines, 1):]
        _print(args, {"tile": tile.id, "lines": lines}, "\n".join(lines))
        return OK
    if command == "wait-output":
        return _wait_output(storage, args, tile, sleep, clock)
    if command == "wait":
        if not tile.is_shell:
            agent_calls.check_not_self(caller, tile.queue_id)
        return _wait_agent(storage, args, tile, sleep, clock)
    if command == "resume":
        tile = _shell_tile(storage, args.tile)
        line = tile_resume.command(tile.resume, tile.folder) if tile.resume else None
        try:
            tile_resume.resume(storage, tile.id)
        except tile_resume.ResumeError as error:
            _print(args, {"tile": tile.id, "error": str(error)}, str(error))
            return CANT
        agent_calls.record(storage, caller, "tile resume", tile_id=tile.id, detail=line or "")
        _print(args, {"tile": tile.id, "typed": line}, _("Typed into tile {id}: {line}").format(id=tile.id, line=line))
        return OK
    if command == "dismiss":
        tile = _shell_tile(storage, args.tile)
        if tile.resume is None:
            print(_("Tile {id} offers nothing to run again.").format(id=tile.id))
            return CANT
        tile_resume.dismiss(storage, tile.id)
        print(_("Dismissed."))
        return OK
    return WRONG
