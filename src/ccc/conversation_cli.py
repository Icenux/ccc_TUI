"""`ccc conversation …` — ccc's conversations driven from the shell, by a person or by another agent (#411).

  list [--folder F] [--all] [--json]      id, name, folder, state, permissions, who started it
  state ID [--json]                       working / blocked / limit / error / done / idle
  send ID PROMPT [--now] [--wait]         into its queue (the task's id back); --now straight into its idle
                                          Claude Code; --wait until it has answered
  wait ID --until idle|blocked|done|any   until it is in that state
  read ID [--turns N] [--json]            its last answer (N last turns), plain text from the transcript
  new FOLDER [--name …] [--mode …] …      a new conversation, as the New conversation window starts one
  account ID NAME [--wait]                move it to another Claude account, with its whole history (#416);
                                          NAME `default` = the account ccc was started with
  auto-switch ID on|off|default           may ccc move it to another account by itself at a usage limit

States: `working` (Claude works, or a task waits to start), `blocked` (waits for you: a tool's approval, a
question), `limit` (paused at a usage limit), `error`, `done` (finished, you haven't looked yet), `idle`.

Exit codes (agent_calls): 0 ok, 1 a wrong argument, 2 timeout, 3 the conversation is in an error / blocked /
at a limit where that wasn't waited for, 4 not allowed (an agent's permissions, see agent_calls)."""
from __future__ import annotations

import argparse
import functools
import json
import os
import time
from datetime import datetime
from pathlib import Path

from ccc import agent_calls, folder_browse, managed_sessions, tile_agents
from ccc.agent_calls import CANT, FORBIDDEN, OK, TIMEOUT, WRONG
from ccc.i18n import _
from ccc.models import DeliveryMode, ItemStatus, PromptRun, QueueStatus, RunStatus

WORKING, BLOCKED, LIMIT, ERROR, DONE, IDLE = "working", "blocked", "limit", "error", "done", "idle"
STATES = (WORKING, BLOCKED, LIMIT, ERROR, DONE, IDLE)
UNTIL = ("idle", "blocked", "done", "any")
POLL_SECONDS = 2.0
MODELS = ("opus", "sonnet", "haiku", "fable")
EFFORTS = ("low", "medium", "high", "xhigh", "max")


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "conversation", help=_("Conversations from the shell: list, state, send, wait, read, new (also for agents)"))
    sub = parser.add_subparsers(dest="conversation_command", required=True)
    as_json = {"action": "store_true", "help": _("as JSON (ids as numbers)")}
    which = {"help": _("the conversation: its id or name")}
    timeout = {"type": float, "default": None, "help": _("give up after this many seconds (exit code 2)")}

    listing = sub.add_parser("list", help=_("The conversations: id, name, folder, state, permissions"))
    listing.add_argument("--folder", default=None, help=_("only the ones in this folder"))
    listing.add_argument("--all", action="store_true", help=_("archived ones too"))
    listing.add_argument("--json", **as_json)

    state = sub.add_parser("state", help=_("What the conversation is doing: working, blocked, limit, error, done, idle"))
    state.add_argument("conversation", **which)
    state.add_argument("--json", **as_json)

    send = sub.add_parser("send", help=_("Send the conversation a prompt (into its queue)"))
    send.add_argument("conversation", **which)
    send.add_argument("prompt")
    send.add_argument("--now", action="store_true",
                      help=_("straight into its Claude Code when that is idle (else into the queue, as it says)"))
    send.add_argument("--wait", action="store_true", help=_("wait until it has answered, then print the answer"))
    send.add_argument("--timeout", **timeout)
    send.add_argument("--json", **as_json)

    wait = sub.add_parser("wait", help=_("Wait until the conversation is in a state"))
    wait.add_argument("conversation", **which)
    wait.add_argument("--until", choices=UNTIL, required=True,
                      help=_("idle: not working; done: finished some work; blocked: waits for you; any: not working "
                             "for whatever reason"))
    wait.add_argument("--timeout", **timeout)
    wait.add_argument("--json", **as_json)

    read = sub.add_parser("read", help=_("The conversation's last answer, as plain text"))
    read.add_argument("conversation", **which)
    read.add_argument("--turns", type=int, default=None, help=_("the last N turns (prompt and answer)"))
    read.add_argument("--last", action="store_true", help=_("only the last answer (the default)"))
    read.add_argument("--json", **as_json)

    new = sub.add_parser("new", help=_("Start a conversation (as the New conversation window does)"))
    new.add_argument("folder")
    new.add_argument("--name", default=None)
    new.add_argument("--model", choices=MODELS, default=None)
    new.add_argument("--effort", choices=EFFORTS, default=None)
    new.add_argument("--mode", choices=tuple(agent_calls.MODES), default=None,
                     help=_("its permissions (default: bypass; an agent's own when an agent starts it)"))
    new.add_argument("--prompt", default=None, help=_("its first prompt"))
    new.add_argument("--board", default=None, help=_("put it on this board too (id or name)"))
    new.add_argument("--worktree", action="store_true", help=_("in a git worktree of its own (needs bypass)"))
    new.add_argument("--headless", action="store_true", help=_("headless (claude -p) instead of an interactive one"))
    new.add_argument("--json", **as_json)

    account = sub.add_parser("account", help=_("Move the conversation to another Claude account, with its whole history"))
    account.add_argument("conversation", **which)
    account.add_argument("account", help=_("the account's name; default = the one ccc was started with"))
    account.add_argument("--wait", action="store_true", help=_("wait until ccc has moved it"))
    account.add_argument("--timeout", type=float, default=60.0, help=_("give up waiting after this many seconds (exit code 2)"))
    account.add_argument("--json", **as_json)

    auto = sub.add_parser("auto-switch", help=_(
        "May ccc move the conversation to another account by itself at a usage limit (default: as Settings say)"))
    auto.add_argument("conversation", **which)
    auto.add_argument("value", choices=("on", "off", "default"))


# --- what a conversation is doing --------------------------------------------------------------

def live_state(queue, proc: Path = tile_agents.PROC) -> tile_agents.AgentState | None:
    """Its interactive Claude Code's own state (tile_agents.ClaudeCode): None when there is none running."""
    if queue.delivery_mode.managed:
        if not managed_sessions.is_running(queue.id):
            return None
        pid = managed_sessions.pane_pid(queue.id)

        def screen() -> str:
            return managed_sessions.capture(queue.id)
    elif queue.delivery_mode == DeliveryMode.LIVE_TERMINAL:
        from ccc.session_discovery import discover_sessions

        found = next((s for s in discover_sessions() if s.session_id == queue.session_id), None)
        pid = found.pid if found is not None else None

        def screen() -> str:
            return ""
    else:
        return None
    if pid is None:
        return None
    processes = tile_agents.read_processes(proc)
    detector = tile_agents.ClaudeCode()
    root = processes.get(pid)
    for process in ([root] if root is not None else []) + tile_agents.descendants(processes, pid):
        if detector.owns(process, proc):
            return detector.state(process, proc, screen)
    return None


def state(storage, queue, proc: Path = tile_agents.PROC) -> str:
    if queue.status == QueueStatus.BLOCKED_ERROR:
        return ERROR
    if queue.status in (QueueStatus.PAUSED_LIMIT, QueueStatus.WAITING_RETRY):
        return LIMIT
    if queue.id in storage.queues_waiting_for_approval():
        return BLOCKED
    live = live_state(queue, proc)
    if live is not None and live.state == tile_agents.BLOCKED:
        return BLOCKED
    if queue.status == QueueStatus.RUNNING or (live is not None and live.state == tile_agents.WORKING):
        return WORKING
    if not queue.paused and not queue.archived and storage.count_ready_items(queue.id):
        return WORKING  # a task waits to start: it is as good as working
    if queue.id in storage.unseen_queue_ids():
        return DONE
    return IDLE


def turn_ended_since(session_id: str, since: datetime) -> bool:
    """Claude Code wrote the end of a turn (`turn_duration`) into the transcript after `since` (naive local)."""
    from ccc.session_discovery import TAIL_BYTES
    from ccc.transcript import find_transcript_path, parse_timestamp

    path = find_transcript_path(session_id)
    if path is None:
        return False
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - TAIL_BYTES))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError:
        return False
    since = since.astimezone()
    for line in reversed(tail.splitlines()):
        try:
            entry = json.loads(line)
            if entry.get("type") == "system" and entry.get("subtype") == "turn_duration":
                return parse_timestamp(entry["timestamp"]) >= since
        except (ValueError, TypeError, AttributeError, KeyError):
            continue
    return False


# --- reading the transcript ---------------------------------------------------------------------

def turns(storage, queue, count: int = 1) -> list[dict]:
    """The last `count` turns: {"prompt", "reply", "at"}. From the transcript; a headless conversation without
    one gives its runs' results."""
    from ccc.transcript import find_transcript_path, parse_transcript_events

    path = find_transcript_path(queue.session_id)
    found: list[dict] = []
    if path is not None:
        events, _offset = parse_transcript_events(path)
        for event in events:
            if event.kind == "human" and not event.text.lstrip().startswith("<"):
                found.append({"prompt": event.text.strip(), "reply": "", "at": event.timestamp.isoformat()})
            elif event.kind == "assistant_text" and found:
                found[-1]["reply"] = (found[-1]["reply"] + "\n\n" + event.text.strip()).strip()
    else:
        for run in storage.runs_for_queue(queue.id):
            if run.review_id is None and run.workflow_run_id is None:
                found.append({"prompt": run.prompt_text, "reply": (run.result_text or "").strip(),
                              "at": run.started_at.isoformat()})
    return found[-count:] if count > 0 else []


# --- the command ------------------------------------------------------------------------------

def _conversation(storage, ref: str):
    from ccc.routines_cli import conversation_id

    return storage.get_queue(conversation_id(storage, ref, include_archived=True))


def _print(args, data: dict, text: str) -> None:
    print(json.dumps(data, ensure_ascii=False) if getattr(args, "json", False) else text)


def runner(run):
    """A ValueError is a wrong argument (1), Forbidden is 4."""
    @functools.wraps(run)
    def wrapper(storage, args, sleep=time.sleep, clock=time.monotonic, caller=None) -> int:
        try:
            return run(storage, args, sleep, clock, caller if caller is not None else agent_calls.find(storage))
        except agent_calls.Forbidden as error:
            _print(args, {"error": str(error), "forbidden": True}, str(error))
            return FORBIDDEN
        except ValueError as error:
            _print(args, {"error": str(error)}, str(error))
            return WRONG
    return wrapper


def _row(storage, queue) -> dict:
    parent = storage.find_queue(queue.parent_id) if queue.parent_id else None
    return {"id": queue.id, "name": queue.name, "folder": queue.project_path, "state": state(storage, queue),
            "mode": agent_calls.mode_name(agent_calls.mode_of(queue.launch_flags)),
            "delivery": queue.delivery_mode.value, "parent": queue.parent_id,
            "parent_name": parent.name if parent else None, "archived": queue.archived}


def _wait(storage, queue_id: int, done, sleep, clock, timeout: float | None) -> tuple[int, str]:
    """Ask `done(queue, state)` (→ an exit code, or None: go on) until it answers or the time is up."""
    deadline = None if timeout is None else clock() + timeout
    while True:
        queue = storage.find_queue(queue_id)
        if queue is None:
            raise ValueError(_("ccc: the conversation is gone"))
        now = state(storage, queue)
        code = done(queue, now)
        if code is not None:
            return code, now
        if deadline is not None and clock() >= deadline:
            return TIMEOUT, now
        sleep(POLL_SECONDS)


def wait_for_state(storage, queue_id: int, until: str, sleep, clock, timeout) -> tuple[int, str]:
    seen_working = []

    def done(queue, now: str):
        if now == WORKING:
            seen_working.append(True)
            return None
        if until == "any":
            return OK
        if until == "blocked":
            return OK if now == BLOCKED else CANT if now in (ERROR, LIMIT) else None
        if now in (BLOCKED, ERROR, LIMIT):
            return CANT
        if until == "idle" or now == DONE or seen_working:
            return OK
        return None

    return _wait(storage, queue_id, done, sleep, clock, timeout)


def wait_for_item(storage, queue_id: int, item_id: int, sleep, clock, timeout) -> tuple[int, str]:
    """Until the task has been answered: a headless run has ended, or the interactive Claude Code it was typed
    into has ended its turn since."""
    def done(queue, now: str):
        item = storage.get_item(item_id)
        if item is None or item.status in (ItemStatus.FAILED, ItemStatus.SKIPPED):
            return CANT
        if item.status == ItemStatus.DONE:
            runs = storage.runs_of_item(item_id)
            if not queue.delivery_mode.managed and queue.delivery_mode != DeliveryMode.LIVE_TERMINAL:
                return OK if runs and runs[-1].status == RunStatus.SUCCESS else CANT
            delivered = runs[-1].started_at if runs else item.added_at
            if turn_ended_since(queue.session_id, delivered):
                return OK
        return CANT if now in (BLOCKED, ERROR, LIMIT) else None

    return _wait(storage, queue_id, done, sleep, clock, timeout)


def _deliver_now(storage, queue, text: str) -> str | None:
    """Type the prompt into the conversation's idle Claude Code; why not (None: done)."""
    from ccc.live_delivery import deliver_to_live_session

    if not (queue.delivery_mode.managed or queue.delivery_mode == DeliveryMode.LIVE_TERMINAL):
        return _("it runs headless — there is no Claude Code to type into")
    if queue.status != QueueStatus.IDLE or storage.count_pending_items(queue.id):
        return _("tasks wait in its queue")
    live = live_state(queue)
    if live is None or live.state != tile_agents.IDLE:
        return _("its Claude Code isn't idle") if live is not None else _("its Claude Code isn't running")
    if queue.delivery_mode.managed:
        result = managed_sessions.paste_and_submit(queue.id, text)
    else:
        result = deliver_to_live_session(queue.session_id, text)
    return None if result.delivered else (result.error or _("typing it in failed"))


def _record_delivery(storage, queue, text: str):
    item = storage.add_delivered_item(queue.id, text)
    now = datetime.now()
    storage.insert_prompt_run(PromptRun(
        id=0, queue_id=queue.id, queue_item_id=item.id, prompt_text=text, started_at=now, finished_at=now,
        status=RunStatus.SUCCESS,
        result_text=_("Delivered to the interactive session — the reply is in the transcript.")))
    return item


def _board(storage, ref: str):
    from ccc import board_layout
    from ccc.tile_cli import find_board

    board = find_board(storage, ref)
    if len(storage.board_tiles(board.id)) >= board_layout.MAX_TILES:
        raise ValueError(_("ccc: the board “{name}” is full ({n} tiles)").format(name=board.name,
                                                                                 n=board_layout.MAX_TILES))
    return board


def _new(storage, args, caller) -> int:
    from ccc import launch_options
    from ccc.orchestrator import send_message, start_conversation
    from ccc.tile_cli import add_tile

    folder = str(Path(args.folder).expanduser().resolve())
    mode = agent_calls.MODES[args.mode] if args.mode else (caller.mode if caller.agent else "perm_skip")
    agent_calls.check_new(storage, caller, mode)
    board = _board(storage, args.board) if args.board else None
    selection = {launch_options.SESSION_NEW, mode}
    if args.model:
        selection.add(f"model_{args.model}")
    if args.effort:
        selection.add(f"effort_{args.effort}")
    queue = start_conversation(storage, folder, frozenset(selection), name=args.name, interactive=not args.headless,
                               worktree=args.worktree)
    if caller.agent:
        storage.set_queue_parent(queue.id, caller.queue_id, caller.depth + 1)
    item = send_message(storage, queue.id, args.prompt) if args.prompt and args.prompt.strip() else None
    tile = add_tile(storage, board, queue_id=queue.id) if board is not None else None
    agent_calls.record(storage, caller, "new", queue.id, tile.id if tile else None,
                       f"{agent_calls.mode_name(mode)} {folder}")
    data = {"conversation": queue.id, "name": queue.name, "folder": queue.project_path,
            "mode": agent_calls.mode_name(mode), "parent": caller.queue_id if caller.agent else None,
            "item": item.id if item else None, "tile": tile.id if tile else None}
    _print(args, data, _("Started conversation {id} “{name}” ({mode}).").format(
        id=queue.id, name=queue.name, mode=agent_calls.mode_name(mode)))
    return OK


@runner
def run(storage, args: argparse.Namespace, sleep=time.sleep, clock=time.monotonic, caller=None) -> int:
    command = args.conversation_command
    if command == "new":
        return _new(storage, args, caller)
    if command == "list":
        folder = str(Path(args.folder).expanduser().resolve()) if args.folder else None
        rows = [_row(storage, q) for q in storage.list_queues()
                if (args.all or not q.archived) and (folder is None or os.path.realpath(q.project_path) == folder)]
        if args.json:
            print(json.dumps({"conversations": rows}, ensure_ascii=False))
        elif not rows:
            print(_("No conversations."))
        for row in rows if not args.json else []:
            parent = "  ← " + str(row["parent_name"] or row["parent"]) if row["parent"] else ""
            print(f"{row['id']:>4}  {row['state']:<8} {row['name'][:24]:<24} {row['mode']:<12} "
                  f"{folder_browse.short(row['folder'])}{parent}")
        return OK

    queue = _conversation(storage, args.conversation)
    if command == "state":
        now = state(storage, queue)
        _print(args, {"conversation": queue.id, "state": now}, now)
        return OK
    if command == "read":
        found = turns(storage, queue, args.turns or 1)
        if args.json:
            print(json.dumps({"conversation": queue.id, "turns": found}, ensure_ascii=False))
        elif args.turns:
            print("\n\n".join(f"› {t['prompt']}\n\n{t['reply']}" for t in found))
        else:
            print(found[-1]["reply"] if found and found[-1]["reply"] else _("(no answer yet)"))
        return OK
    if command == "wait":
        agent_calls.check_not_self(caller, queue.id)
        agent_calls.record(storage, caller, "wait", queue.id, detail=args.until)
        code, now = wait_for_state(storage, queue.id, args.until, sleep, clock, args.timeout)
        _print(args, {"conversation": queue.id, "state": now, "timeout": code == TIMEOUT}, now)
        return code
    if command == "send":
        text = args.prompt.strip()
        if not text:
            raise ValueError(_("ccc: the prompt is empty"))
        if args.wait:
            agent_calls.check_not_self(caller, queue.id)
        if queue.archived:
            raise ValueError(_("'{name}' is archived — restore it from the Archive first.").format(name=queue.name))
        why = _deliver_now(storage, queue, text) if args.now else None
        if args.now and why is None:
            item, how = _record_delivery(storage, queue, text), "now"
            message = _("Typed into “{name}” (task {item}).")
        else:
            from ccc.orchestrator import send_message

            item, how = send_message(storage, queue.id, text), "queue"
            message = _("Queued in “{name}” as task {item}.")
            if why:
                message = _("Not now: {why}.").format(why=why) + " " + message
        agent_calls.record(storage, caller, "send", queue.id, detail=f"{how}: {text[:200]}")
        data = {"conversation": queue.id, "item": item.id, "delivered": how}
        if not args.wait:
            _print(args, data, message.format(name=queue.name, item=item.id))
            return OK
        if not args.json:
            print(message.format(name=queue.name, item=item.id), flush=True)
        code, now = wait_for_item(storage, queue.id, item.id, sleep, clock, args.timeout)
        found = turns(storage, storage.get_queue(queue.id), 1) if code == OK else []
        reply = found[-1]["reply"] if found else ""
        data |= {"state": now, "timeout": code == TIMEOUT, "reply": reply if code == OK else None}
        if args.json:
            print(json.dumps(data, ensure_ascii=False))
        else:
            print(reply if code == OK else now)
        return code
    if command == "account":
        return _switch_account(storage, args, queue, sleep, clock, caller)
    if command == "auto-switch":
        from ccc import account_switch

        if caller.agent:
            raise agent_calls.Forbidden(_("Only you move a conversation to another account, not an agent."))
        storage.set_queue_switch_account(queue.id, {"on": True, "off": False}.get(args.value))
        print(_("“{name}” at a usage limit: move to another account — {value}.").format(
            name=queue.name, value=account_switch.setting_text(storage, storage.get_queue(queue.id))))
        return OK
    return WRONG


def account_name(value: str) -> str:
    """An account as given on the command line: `default` (unless an account has that name) or "" is the one
    ccc was started with."""
    from ccc import profiles

    value = value.strip()
    return "" if value in ("", "default") and profiles.get(value) is None else value


def _switch_account(storage, args, queue, sleep, clock, caller) -> int:
    """`account`: ask for the switch (the daemon does it once Claude isn't working in it); --wait for it."""
    from ccc import account_switch

    if caller.agent:
        raise agent_calls.Forbidden(_("Only you move a conversation to another account, not an agent."))
    target = account_name(args.account)
    try:
        account_switch.request(storage, queue.id, target)
    except account_switch.SwitchError as error:
        raise ValueError(str(error)) from error
    name = account_switch.label(target)
    if not args.wait:
        _print(args, {"conversation": queue.id, "account": target, "done": False},
               _("“{name}” moves to {account} as soon as Claude isn't working in it.").format(name=queue.name, account=name))
        return OK
    deadline = clock() + args.timeout
    while (now := storage.find_queue(queue.id)) is not None and now.switch_to is not None:
        if clock() >= deadline:
            _print(args, {"conversation": queue.id, "account": now.profile, "done": False, "timeout": True},
                   _("Not moved yet (is ccc's daemon running?)."))
            return TIMEOUT
        sleep(POLL_SECONDS)
    if now is not None and now.profile == target:
        _print(args, {"conversation": queue.id, "account": target, "done": True},
               _("“{name}” runs under {account} now.").format(name=queue.name, account=name))
        return OK
    _print(args, {"conversation": queue.id, "account": now.profile if now else None, "done": False},
           _("“{name}” could not move to {account} (Notifications say why).").format(name=queue.name, account=name))
    return CANT
