"""Agents driving ccc (#411): who calls (agent_calls), `ccc conversation …`, `ccc tile new/run/read/wait-output/
wait`, the hint conversations get, what the conversation's detail shows."""
import argparse
import json
import os
from datetime import datetime, timedelta

import pytest

from ccc import agent_calls, board_tmux, conversation_cli, managed_sessions, tile_agents, tile_cli, tile_resume
from ccc.agent_calls import Caller
from ccc.live_delivery import DeliveryResult
from ccc.models import DeliveryMode, ItemStatus, PromptRun, QueueStatus, RunStatus
from ccc.storage import Storage

ACCEPT = ["--permission-mode", "acceptEdits"]


@pytest.fixture
def storage(tmp_path):
    return Storage(tmp_path / "ccc.db")


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "projekty" / "web"
    path.mkdir(parents=True)
    return path


def _agent(queue=None, mode="perm_accept_edits", depth=0):
    return Caller(True, 100, queue.session_id if queue else None, queue.id if queue else None, mode, depth)


def _parse(*argv):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command")
    conversation_cli.add_parser(sub)
    tile_cli.add_parser(sub)
    return parser.parse_args(list(argv))


class Clock:
    """time that moves only when the command sleeps; `on_sleep` changes the world meanwhile."""

    def __init__(self, on_sleep=None):
        self.now = 0.0
        self.on_sleep = on_sleep

    def sleep(self, seconds):
        self.now += seconds
        if self.on_sleep:
            self.on_sleep(self.now)

    def __call__(self):
        return self.now


def _conv(storage, *argv, caller=None, clock=None):
    clock = clock or Clock()
    return conversation_cli.run(storage, _parse("conversation", *argv), clock.sleep, clock,
                                caller or agent_calls.PERSON)


def _tile(storage, *argv, caller=None, clock=None):
    clock = clock or Clock()
    return tile_cli.run(storage, _parse("tile", *argv), clock.sleep, clock, caller or agent_calls.PERSON)


# --- who calls --------------------------------------------------------------------------------------

def _process(root, pid, comm, ppid, argv, env=None):
    folder = root / str(pid)
    folder.mkdir(parents=True)
    (folder / "stat").write_text(f"{pid} ({comm}) S {ppid} {pid} {pid} 0 -1 0\n")
    (folder / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
    (folder / "environ").write_bytes(b"\0".join(f"{k}={v}".encode() for k, v in (env or {}).items()))


def test_an_agent_is_the_claude_code_above_the_command_and_its_conversation(storage, folder, tmp_path):
    queue = storage.create_queue("web", str(folder), "sess-1", launch_flags=ACCEPT)
    storage.set_queue_parent(queue.id, None, 1)
    config = tmp_path / "claude"
    (config / "sessions").mkdir(parents=True)
    (config / "sessions" / "100.json").write_text(json.dumps({"sessionId": "sess-1", "status": "busy"}))
    proc = tmp_path / "proc"
    _process(proc, 100, "claude", 50, ["claude", "--resume", "other"], {"CLAUDE_CONFIG_DIR": str(config)})
    _process(proc, 200, "bash", 100, ["/bin/bash", "-c", "ccc conversation list"])
    _process(proc, 300, "python3", 200, ["python3", "ccc"], {"CCC_QUEUE_ID": "999"})
    caller = agent_calls.identify(storage, 300, proc)
    assert caller == Caller(True, 100, "sess-1", queue.id, "perm_accept_edits", 1)
    # without its own report, the session it was started with
    (config / "sessions" / "100.json").unlink()
    assert agent_calls.identify(storage, 300, proc).session_id == "other"


def test_claude_code_outside_ccc_is_an_agent_with_the_permissions_it_was_started_with(storage, tmp_path):
    proc = tmp_path / "proc"
    _process(proc, 100, "claude", 50, ["claude", "--permission-mode", "plan"])
    _process(proc, 300, "python3", 100, ["python3", "ccc"])
    caller = agent_calls.identify(storage, 300, proc)
    assert caller.agent and caller.queue_id is None and caller.mode == "perm_plan"


def test_no_claude_code_above_is_a_person(storage, tmp_path):
    proc = tmp_path / "proc"
    _process(proc, 200, "bash", 1, ["-bash"])
    _process(proc, 300, "python3", 200, ["python3", "ccc"])
    assert agent_calls.identify(storage, 300, proc) == agent_calls.PERSON


@pytest.mark.parametrize("flags, mode", [
    (None, "perm_skip"), (["--dangerously-skip-permissions"], "perm_skip"), (["--permission-mode", "plan"], "perm_plan"),
    (ACCEPT, "perm_accept_edits"), (["--permission-mode", "auto"], "perm_auto"), ([], "perm_manual"),
    (["--model", "opus"], "perm_manual"),
])
def test_the_permission_mode_of_launch_flags(flags, mode):
    assert agent_calls.mode_of(flags) == mode


# --- conversation new: what an agent may start ------------------------------------------------------

def test_an_agent_starts_a_conversation_with_its_own_permissions_and_is_its_parent(storage, folder, capsys):
    parent = storage.create_queue("lead", str(folder), "s-lead", launch_flags=ACCEPT)
    caller = _agent(parent)
    assert _conv(storage, "new", str(folder), "--name", "reviewer", "--prompt", "Review it.", "--json",
                 caller=caller) == 0
    data = json.loads(capsys.readouterr().out)
    child = storage.get_queue(data["conversation"])
    assert data["mode"] == "accept-edits" and data["parent"] == parent.id and data["item"]
    assert agent_calls.mode_of(child.launch_flags) == "perm_accept_edits"
    assert (child.parent_id, child.agent_depth, child.delivery_mode) == (parent.id, 1, DeliveryMode.INTERACTIVE)
    assert storage.count_ready_items(child.id) == 1
    assert [c["action"] for c in storage.agent_calls(child.id)] == ["new"]


def test_an_agent_cant_start_a_conversation_with_more_permissions(storage, folder, capsys):
    parent = storage.create_queue("lead", str(folder), "s-lead", launch_flags=ACCEPT)
    assert _conv(storage, "new", str(folder), "--mode", "bypass", caller=_agent(parent)) == 4
    assert "more permissions" in capsys.readouterr().out
    assert len(storage.list_queues()) == 1
    assert _conv(storage, "new", str(folder), "--mode", "plan", "--headless", caller=_agent(parent)) == 0


def test_agents_start_conversations_only_so_deep_and_so_many_an_hour(storage, folder, capsys):
    deep = storage.create_queue("deep", str(folder), "s-deep", launch_flags=ACCEPT)
    assert _conv(storage, "new", str(folder), caller=_agent(deep, depth=2)) == 4
    assert "2 deep" in capsys.readouterr().out
    storage.set_setting(agent_calls.DEPTH_KEY, "3")
    assert _conv(storage, "new", str(folder), caller=_agent(deep, depth=2)) == 0
    storage.set_setting(agent_calls.PER_HOUR_KEY, "1")
    assert _conv(storage, "new", str(folder), caller=_agent(deep)) == 4
    assert "last hour" in capsys.readouterr().out.splitlines()[-1]
    # a person has no limits
    assert _conv(storage, "new", str(folder), "--mode", "bypass") == 0


def test_check_new_counts_only_the_last_hour(storage):
    caller = _agent(mode="perm_skip")
    storage.set_setting(agent_calls.PER_HOUR_KEY, "1")
    storage.add_agent_call(None, "x", "new", 1)
    with pytest.raises(agent_calls.Forbidden):
        agent_calls.check_new(storage, caller, "perm_skip")
    agent_calls.check_new(storage, caller, "perm_skip", now=datetime.now() + timedelta(hours=2))


def test_new_puts_it_on_a_board(storage, folder, monkeypatch, capsys):
    synced = []
    monkeypatch.setattr(board_tmux, "sync", lambda storage, board_id: synced.append(board_id))
    board = storage.create_board("Team", 2)
    assert _conv(storage, "new", str(folder), "--board", "Team", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    [tile] = storage.board_tiles(board.id)
    assert (tile.id, tile.queue_id) == (data["tile"], data["conversation"]) and synced == [board.id]
    assert _conv(storage, "new", str(folder), "--board", "nope") == 1


# --- state ------------------------------------------------------------------------------------------

def test_the_state_of_a_headless_conversation(storage, folder):
    queue = storage.create_queue("web", str(folder), "s1")
    assert conversation_cli.state(storage, queue) == "idle"
    item = storage.add_queue_item(queue.id, "go")
    assert conversation_cli.state(storage, storage.get_queue(queue.id)) == "working"
    storage.set_item_status(item.id, ItemStatus.DONE)
    storage.insert_prompt_run(PromptRun(0, queue.id, item.id, "go", datetime.now(), datetime.now(), RunStatus.SUCCESS))
    assert conversation_cli.state(storage, storage.get_queue(queue.id)) == "done"
    storage.mark_seen(queue.id)
    assert conversation_cli.state(storage, storage.get_queue(queue.id)) == "idle"
    storage.create_permission_request(queue.id, "Bash", {"command": "ls"})
    assert conversation_cli.state(storage, storage.get_queue(queue.id)) == "blocked"
    storage.update_queue_status(queue.id, QueueStatus.PAUSED_LIMIT)
    assert conversation_cli.state(storage, storage.get_queue(queue.id)) == "limit"
    storage.update_queue_status(queue.id, QueueStatus.BLOCKED_ERROR, last_error="boom")
    assert conversation_cli.state(storage, storage.get_queue(queue.id)) == "error"


def test_a_task_scheduled_for_later_isnt_work_now(storage, folder):
    queue = storage.create_queue("web", str(folder), "s1")
    storage.add_queue_item(queue.id, "later", not_before=datetime.now() + timedelta(hours=1))
    assert conversation_cli.state(storage, queue) == "idle"


def test_an_interactive_conversation_says_what_its_claude_code_does(storage, folder, monkeypatch):
    queue = storage.create_queue("web", str(folder), "s1", delivery_mode=DeliveryMode.INTERACTIVE)
    live = {"state": tile_agents.WORKING}
    monkeypatch.setattr(conversation_cli, "live_state",
                        lambda queue, proc=None: tile_agents.AgentState("claude", live["state"], "test"))
    assert conversation_cli.state(storage, queue) == "working"
    live["state"] = tile_agents.BLOCKED
    assert conversation_cli.state(storage, queue) == "blocked"
    live["state"] = tile_agents.IDLE
    assert conversation_cli.state(storage, queue) == "idle"


def test_list_and_state_commands(storage, folder, capsys):
    parent = storage.create_queue("lead", str(folder), "s-lead")
    child = storage.create_queue("reviewer", str(folder), "s-rev", launch_flags=["--permission-mode", "plan"])
    storage.set_queue_parent(child.id, parent.id, 1)
    assert _conv(storage, "list", "--json") == 0
    rows = {r["name"]: r for r in json.loads(capsys.readouterr().out)["conversations"]}
    assert (rows["reviewer"]["mode"], rows["reviewer"]["parent_name"], rows["lead"]["mode"]) == ("plan", "lead", "bypass")
    assert _conv(storage, "list") == 0
    assert "← lead" in capsys.readouterr().out
    assert _conv(storage, "state", "reviewer") == 0
    assert capsys.readouterr().out.strip() == "idle"
    assert _conv(storage, "state", "nobody") == 1


# --- send, wait, read -------------------------------------------------------------------------------

def _transcript(session_id, entries):
    root = os.environ["CLAUDE_CONFIG_DIR"]
    path = os.path.join(root, "projects", "-projekty-web", f"{session_id}.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        for entry in entries:
            f.write(json.dumps(entry) + "\n")


def _said(kind, text, at):
    stamp = at.astimezone().isoformat()
    if kind == "user":
        return {"type": "user", "timestamp": stamp, "message": {"role": "user", "content": text}}
    if kind == "assistant":
        return {"type": "assistant", "timestamp": stamp, "message": {"content": [{"type": "text", "text": text}]}}
    return {"type": "system", "subtype": "turn_duration", "timestamp": stamp}


def test_send_queues_the_prompt(storage, folder, capsys):
    queue = storage.create_queue("web", str(folder), "s1")
    assert _conv(storage, "send", "web", "Run the tests.", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data == {"conversation": queue.id, "item": data["item"], "delivered": "queue"}
    assert storage.get_item(data["item"]).prompt_text == "Run the tests."
    assert _conv(storage, "send", "web", "  ") == 1


def test_send_wait_returns_a_headless_answer(storage, folder, capsys):
    queue = storage.create_queue("web", str(folder), "s1")

    def daemon(now):  # the daemon runs the task meanwhile
        item = storage.next_pending_item(queue.id)
        if item is not None and now >= 4:
            storage.set_item_status(item.id, ItemStatus.DONE)
            storage.insert_prompt_run(PromptRun(0, queue.id, item.id, item.prompt_text, datetime.now(),
                                                datetime.now(), RunStatus.SUCCESS, result_text="All 12 passed."))

    assert _conv(storage, "send", "web", "Run the tests.", "--wait", "--json", clock=Clock(daemon)) == 0
    data = json.loads(capsys.readouterr().out)
    assert (data["reply"], data["state"], data["timeout"]) == ("All 12 passed.", "done", False)


def test_send_wait_gives_up_after_the_timeout_and_on_an_error(storage, folder, capsys):
    queue = storage.create_queue("web", str(folder), "s1")
    assert _conv(storage, "send", "web", "Go.", "--wait", "--timeout", "10") == 2
    capsys.readouterr()

    def fails(now):
        storage.update_queue_status(queue.id, QueueStatus.BLOCKED_ERROR, last_error="boom")

    assert _conv(storage, "send", "web", "Go.", "--wait", clock=Clock(fails)) == 3
    assert capsys.readouterr().out.splitlines()[-1] == "error"


def test_a_conversation_cant_wait_for_itself(storage, folder, capsys):
    queue = storage.create_queue("web", str(folder), "s1")
    me = _agent(queue, mode="perm_skip")
    assert _conv(storage, "send", "web", "Go.", "--wait", caller=me) == 4
    assert _conv(storage, "wait", "web", "--until", "idle", caller=me) == 4
    assert storage.count_pending_items(queue.id) == 0
    assert _conv(storage, "send", "web", "Go.", caller=me) == 0  # without waiting it may


def test_send_now_types_into_an_idle_claude_code_and_waits_for_its_turn(storage, folder, monkeypatch, capsys):
    queue = storage.create_queue("web", str(folder), "s1", delivery_mode=DeliveryMode.INTERACTIVE)
    pasted = []
    monkeypatch.setattr(conversation_cli, "live_state",
                        lambda queue, proc=None: tile_agents.AgentState("claude", tile_agents.IDLE, "test"))
    monkeypatch.setattr(managed_sessions, "paste_and_submit",
                        lambda queue_id, text: pasted.append(text) or DeliveryResult(True))
    start = datetime.now()

    def claude(now):
        if now >= 4:
            _transcript("s1", [_said("user", "Explain it.", start + timedelta(seconds=1)),
                               _said("assistant", "It is a cache.", start + timedelta(seconds=2)),
                               _said("end", "", start + timedelta(seconds=3))])

    assert _conv(storage, "send", "web", "Explain it.", "--now", "--wait", "--json", clock=Clock(claude)) == 0
    data = json.loads(capsys.readouterr().out)
    assert pasted == ["Explain it."] and data["delivered"] == "now" and data["reply"] == "It is a cache."
    assert storage.get_item(data["item"]).status == ItemStatus.DONE


def test_send_now_queues_it_when_claude_code_isnt_idle(storage, folder, monkeypatch, capsys):
    storage.create_queue("web", str(folder), "s1", delivery_mode=DeliveryMode.INTERACTIVE)
    monkeypatch.setattr(conversation_cli, "live_state",
                        lambda queue, proc=None: tile_agents.AgentState("claude", tile_agents.WORKING, "test"))
    assert _conv(storage, "send", "web", "Explain it.", "--now") == 0
    out = capsys.readouterr().out
    assert "Not now: its Claude Code isn't idle." in out and "Queued" in out
    headless = storage.create_queue("api", str(folder), "s2")
    assert _conv(storage, "send", str(headless.id), "Go.", "--now") == 0
    assert "headless" in capsys.readouterr().out


def test_wait_until_done_needs_some_work_finished(storage, folder, capsys):
    queue = storage.create_queue("web", str(folder), "s1")
    item = storage.add_queue_item(queue.id, "go")

    def finishes(now):
        if now >= 6:
            storage.set_item_status(item.id, ItemStatus.DONE)

    assert _conv(storage, "wait", "web", "--until", "done", "--json", clock=Clock(finishes)) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "idle"
    # idle from the start: done never comes
    assert _conv(storage, "wait", "web", "--until", "done", "--timeout", "6") == 2
    assert _conv(storage, "wait", "web", "--until", "idle") == 0
    assert _conv(storage, "wait", "web", "--until", "any") == 0


def test_wait_for_blocked(storage, folder, capsys):
    queue = storage.create_queue("web", str(folder), "s1")
    storage.add_queue_item(queue.id, "go")

    def asks(now):
        storage.create_permission_request(queue.id, "Bash", {"command": "rm -r build"})

    assert _conv(storage, "wait", "web", "--until", "blocked", clock=Clock(asks)) == 0
    assert _conv(storage, "wait", "web", "--until", "idle") == 3  # waits for a person: not what was waited for


def test_read_the_last_answer_and_turns(storage, folder, capsys):
    queue = storage.create_queue("web", str(folder), "s1")
    start = datetime.now()
    _transcript("s1", [
        _said("user", "First?", start), _said("assistant", "One.", start), _said("end", "", start),
        _said("user", "<command-name>/clear</command-name>", start),
        _said("user", "Second?", start), _said("assistant", "Two,", start), _said("assistant", "and more.", start),
    ])
    assert _conv(storage, "read", "web") == 0
    assert capsys.readouterr().out.strip() == "Two,\n\nand more."
    assert _conv(storage, "read", str(queue.id), "--turns", "2", "--json") == 0
    turns = json.loads(capsys.readouterr().out)["turns"]
    assert [(t["prompt"], t["reply"]) for t in turns] == [("First?", "One."), ("Second?", "Two,\n\nand more.")]


def test_turn_ended_since(storage):
    start = datetime.now()
    _transcript("s1", [_said("user", "x", start), _said("end", "", start + timedelta(seconds=5))])
    assert conversation_cli.turn_ended_since("s1", start)
    assert not conversation_cli.turn_ended_since("s1", start + timedelta(seconds=10))
    assert not conversation_cli.turn_ended_since("missing", start)


# --- tiles ------------------------------------------------------------------------------------------

@pytest.fixture
def shell(storage, folder, monkeypatch):
    """A board with one shell tile whose tmux is faked."""
    monkeypatch.setattr(board_tmux, "sync", lambda storage, board_id: None)
    board = storage.create_board("Team", 2)
    [tile] = storage.set_board_tiles(board.id, [(None, None, str(folder))])
    fake = {"screen": "$ \n", "typed": [], "busy": None}
    monkeypatch.setattr(managed_sessions, "ensure_shell", lambda tile_id, folder: True)
    monkeypatch.setattr(managed_sessions, "shell_running", lambda tile_id: True)
    monkeypatch.setattr(managed_sessions, "shell_pids", lambda: {tile.id: 4000})
    monkeypatch.setattr(managed_sessions, "line_position", lambda target: 41)
    monkeypatch.setattr(managed_sessions, "type_in_shell", lambda tile_id, line: fake["typed"].append(line) or True)
    monkeypatch.setattr(managed_sessions, "capture_text",
                        lambda target, last=0, since=None: fake.setdefault("since", []).append(since) or fake["screen"])
    monkeypatch.setattr(tile_resume, "foreground", lambda pid, proc=None: fake["busy"])
    return board, tile, fake


def test_tile_new_makes_a_shell_tile(storage, shell, folder, capsys):
    board, _tile_, _fake = shell
    assert _tile(storage, "new", "--board", "Team", "--folder", str(folder), "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["number"] == 2 and storage.find_board_tile(data["tile"]).folder == str(folder)
    assert _tile(storage, "new", "--board", "Team", "--folder", str(folder / "nope")) == 1


def test_tile_run_types_the_command_and_says_where_its_output_starts(storage, shell, capsys):
    _board, tile, fake = shell
    assert _tile(storage, "run", str(tile.id), "pytest -q", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {"tile": tile.id, "line": 41}
    assert fake["typed"] == ["pytest -q"]
    fake["busy"] = 4100  # something runs in it
    assert _tile(storage, "run", str(tile.id), "ls") == 3
    assert _tile(storage, "run", str(tile.id), "q", "--force") == 0
    assert fake["typed"] == ["pytest -q", "q"]


def test_tile_run_is_for_shell_tiles(storage, shell, folder, capsys):
    board, tile, _fake = shell
    queue = storage.create_queue("web", str(folder), "s1")
    tiles = storage.set_board_tiles(board.id, [(tile.id, None, tile.folder), (None, queue.id, None)])
    assert _tile(storage, "run", str(tiles[1].id), "ls") == 1
    assert "ccc conversation send" in capsys.readouterr().out


def test_tile_read_and_wait_output(storage, shell, capsys):
    _board, tile, fake = shell
    fake["screen"] = "$ pytest -q\n....\n\n\n"
    assert _tile(storage, "read", str(tile.id), "--lines", "1") == 0
    assert capsys.readouterr().out == "....\n"

    def finishes(now):
        if now >= 2:
            fake["screen"] = "$ pytest -q\n....\n4 passed in 0.1s\n$ \n"

    assert _tile(storage, "wait-output", str(tile.id), "--regex", r"\d+ (passed|failed)", "--after-line", "41",
                 "--json", clock=Clock(finishes)) == 0
    assert json.loads(capsys.readouterr().out)["line"] == "4 passed in 0.1s"
    assert set(fake["since"]) == {None, 41}
    assert _tile(storage, "wait-output", str(tile.id), "--regex", "failed", "--timeout", "2") == 2
    assert _tile(storage, "wait-output", str(tile.id), "--regex", "(") == 1


def test_tile_wait_for_the_agent_in_it(storage, shell, monkeypatch, capsys):
    _board, tile, _fake = shell
    states = iter([tile_agents.WORKING, tile_agents.WORKING, tile_agents.IDLE])
    monkeypatch.setattr(tile_agents, "detect",
                        lambda pid, screen, processes=None, tile_id=None: tile_agents.AgentState("claude", next(states), "t"))
    assert _tile(storage, "wait", str(tile.id), "--until", "done") == 0
    assert capsys.readouterr().out.strip() == "idle"
    monkeypatch.setattr(tile_agents, "detect", lambda pid, screen, processes=None, tile_id=None: None)
    assert _tile(storage, "wait", str(tile.id), "--until", "idle") == 3


def test_an_agents_tile_calls_are_recorded(storage, shell, folder):
    _board, tile, _fake = shell
    lead = storage.create_queue("lead", str(folder), "s-lead")
    assert _tile(storage, "run", str(tile.id), "make", caller=_agent(lead, mode="perm_skip")) == 0
    [call] = storage.agent_calls(lead.id)
    assert (call["action"], call["tile_id"], call["detail"]) == ("tile run", tile.id, "make")


# --- what conversations are told, and what their detail shows ---------------------------------------

def test_the_hint_conversations_are_started_with(storage):
    flags = agent_calls.hint_flags(storage)
    assert flags[0] == "--append-system-prompt" and "conversation list|state|send|wait|read|new" in flags[1]
    storage.set_setting(agent_calls.HINT_KEY, "off")
    assert agent_calls.hint_flags(storage) == []


def test_the_detail_shows_who_started_it_and_what_agents_did(storage, folder):
    from ccc.tui.queue_detail import agent_lines

    lead = storage.create_queue("lead", str(folder), "s-lead")
    child = storage.create_queue("reviewer", str(folder), "s-rev")
    storage.set_queue_parent(child.id, lead.id, 1)
    storage.add_agent_call(lead.id, "conversation 1 “lead”", "send", child.id, detail="queue: Review it.")
    lines = [str(line) for line in agent_lines(storage, storage.get_queue(child.id))]
    assert lines[0] == f"Started by: conversation {lead.id} “lead”"
    assert "conversation 1 “lead” → here: send queue: Review it." in lines[1]
    assert agent_lines(storage, lead)[0].plain.endswith(f"→ conversation {child.id}: send queue: Review it.")
