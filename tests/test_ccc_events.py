"""Events of ccc itself that start workflows (#415): the `ccc` trigger, where each event is raised, and the
guard against loops."""
import asyncio
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from ccc import ccc_events, pipeline_events, pipelines, permission_mcp
from ccc.launch_options import DEFAULT_SELECTION
from ccc.models import PipelineStatus, QueueStatus
from ccc.orchestrator import QueueRuntime, start_conversation
from ccc.storage import Storage


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setenv("CCC_SECRETS_FILE", str(tmp_path / "secrets.json"))
    monkeypatch.delenv(ccc_events.CHAIN_ENV, raising=False)
    return Storage(tmp_path / "history.db")


def _flow(name="flow", on="conversation.created", nodes=None, **trigger):
    return {"name": name, "triggers": [{"type": "ccc", "on": on, **trigger}],
            "nodes": nodes or [{"id": "a", "type": "shell", "command": "true"}]}


def _listen(storage, name="flow", on="*", **trigger):
    pipelines.save(storage, _flow(name, on, **trigger))
    pipelines.set_enabled(storage, name, True)
    asyncio.run(pipeline_events.fire(storage))  # the first look only remembers


def _names(storage):
    return [e["name"] for e in storage.ccc_events_after(0)]


def _fire(storage, now=None):
    return asyncio.run(pipeline_events.fire(storage, now))


# --- the trigger ---


def test_the_trigger_takes_one_event_a_list_or_a_group():
    assert pipelines.validate(_flow(on="task.failed"))["triggers"][0] == {
        "type": "ccc", "on": ["task.failed"], "conversation": "", "folder": "", "board": ""}
    clean = pipelines.validate(_flow(on=["limit.hit", "conversation.*"], folder="~/projekty"))["triggers"][0]
    assert clean["on"] == ["limit.hit", "conversation.*"] and clean["folder"] == "~/projekty"
    assert pipeline_events.describe(clean) == "ccc: limit.hit, conversation.* (folder ~/projekty)"


@pytest.mark.parametrize("on", ["", "nothing.happened", [], ["task.failed", 3], "worktree.*.x", None])
def test_a_wrong_event_says_which_there_are(on):
    with pytest.raises(ValueError, match="task.failed"):
        pipelines.validate(_flow(on=on))


def test_nothing_is_kept_while_no_workflow_that_is_on_listens(storage):
    storage.create_queue("web", "/projekty/web", "s1")
    pipelines.save(storage, _flow())
    pipelines.set_enabled(storage, "flow", False)
    storage.create_queue("api", "/projekty/api", "s2")
    assert _names(storage) == []
    pipelines.set_enabled(storage, "flow", True)
    storage.create_queue("docs", "/projekty/docs", "s3")
    assert _names(storage) == ["conversation.created"]


def test_an_event_starts_the_workflows_that_wait_for_it(storage):
    _listen(storage, on="conversation.created")
    _listen(storage, "other", on="task.failed")
    queue = storage.create_queue("web", "/projekty/web", "s1")
    runs = _fire(storage)
    assert [(r.pipeline, r.trigger) for r in runs] == [("flow", "ccc")]
    event = runs[0].event
    assert event["on"] == "conversation.created" and event["conversation_id"] == queue.id
    assert event["conversation"] == "web" and event["folder"] == "/projekty/web" and event["chain"] == []
    assert event["mode"] == "headless" and event["parent_id"] is None
    assert _fire(storage) == []  # each event once


def test_what_was_there_before_the_first_look_starts_nothing(storage):
    pipelines.save(storage, _flow())
    storage.create_queue("web", "/projekty/web", "s1")
    assert _fire(storage) == []
    storage.create_queue("api", "/projekty/api", "s2")
    assert len(_fire(storage)) == 1


def test_an_old_event_starts_nothing(storage):
    _listen(storage, on="conversation.created")
    storage.create_queue("web", "/projekty/web", "s1")
    assert _fire(storage, datetime.now() + timedelta(minutes=11)) == []


@pytest.mark.parametrize("trigger, fires", [
    ({"conversation": "web"}, True), ({"conversation": "api"}, False),
    ({"folder": "/projekty"}, True), ({"folder": "/projekty/web"}, True), ({"folder": "/projekty/we"}, False),
    ({"folder": "/other"}, False),
])
def test_filters(storage, trigger, fires):
    _listen(storage, on="conversation.*", **trigger)
    storage.create_queue("web", "/projekty/web", "s1")
    assert bool(_fire(storage)) is fires


def test_the_board_filter_and_a_conversation_by_its_id(storage):
    _listen(storage, on="tile.state", board="work")
    _listen(storage, "by-id", on="task.failed", conversation="7")
    ccc_events.emit(storage, "tile.state", {"tile": 1, "board_id": 2, "board": "home", "state": "idle"})
    ccc_events.emit(storage, "tile.state", {"tile": 3, "board_id": 4, "board": "work", "state": "idle"})
    ccc_events.emit(storage, "task.failed", {"conversation_id": 7, "conversation": "web"})
    assert sorted((r.pipeline, r.event.get("tile")) for r in _fire(storage)) == [("by-id", None), ("flow", 3)]


# --- loops ---


def test_an_event_from_a_workflows_own_run_never_starts_it_again(storage):
    _listen(storage, on="notification")
    _listen(storage, "watcher", on="notification")
    token = ccc_events.set_chain(["flow"])
    try:
        storage.add_notification("from the flow's run")
    finally:
        ccc_events.reset_chain(token)
    runs = _fire(storage)
    assert [r.pipeline for r in runs] == ["watcher"] and runs[0].event["chain"] == ["flow"]


def test_the_chain_comes_through_the_environment_too(storage, monkeypatch):
    _listen(storage, on="notification")
    monkeypatch.setenv(ccc_events.CHAIN_ENV, "a,flow,../bad")
    storage.add_notification("from a shell node")
    assert storage.ccc_events_after(0)[-1]["chain"] == ["a", "flow"]
    assert _fire(storage) == []


def test_no_chain_longer_than_the_depth_limit(storage):
    _listen(storage, on="notification")
    token = ccc_events.set_chain([f"w{i}" for i in range(pipelines.MAX_DEPTH)])
    try:
        storage.add_notification("deep")
    finally:
        ccc_events.reset_chain(token)
    assert _fire(storage) == []


def test_at_most_so_many_runs_a_minute(storage, monkeypatch):
    monkeypatch.setattr(ccc_events, "PER_MINUTE", 3)
    _listen(storage, on="notification")
    now = datetime.now()
    for i in range(5):
        storage.add_notification(f"n{i}")
    assert len(_fire(storage, now)) == 3
    storage.add_notification("later")
    assert len(_fire(storage, now + timedelta(minutes=1))) == 1


def test_a_run_carries_its_chain_to_what_it_emits_and_to_its_programs(storage):
    _listen(storage, "other", on="notification")
    async def note(node, ctx):
        storage.add_notification("inside")
        return {}

    pipelines.save(storage, {"name": "flow", "nodes": [
        {"id": "env", "type": "shell", "command": f"echo ${ccc_events.CHAIN_ENV}"},
        {"id": "n", "type": "if", "value": "x", "op": "true"}]})
    run = pipelines.start(storage, "flow", here=True, event={"chain": ["first"]})
    finished = asyncio.run(pipelines.execute(storage, run, pipelines.Executors(poll=0.02, **{"if": note}), {},
                                             poll=0.02))
    assert finished.status == PipelineStatus.SUCCEEDED
    outputs = {n.node: n.output for n in storage.node_runs(run.id)}
    assert "first,flow" in outputs["env"]
    assert storage.ccc_events_after(0)[-1]["chain"] == ["first", "flow"]
    assert ccc_events.chain() == []  # only while the run executes


# --- where each event comes from ---


def test_conversation_archived_and_deleted(storage):
    _listen(storage)
    queue = storage.create_queue("web", "/projekty/web", "s1")
    storage.set_queue_archived(queue.id, True)
    storage.set_queue_archived(queue.id, True)  # already archived: nothing new
    storage.set_queue_archived(queue.id, False)
    storage.delete_queue(queue.id)
    assert _names(storage) == ["conversation.created", "conversation.archived", "conversation.deleted"]
    deleted = storage.ccc_events_after(0)[-1]["data"]
    assert deleted == {"conversation_id": queue.id, "conversation": "web", "folder": "/projekty/web"}


def test_notification(storage):
    _listen(storage)
    found = storage.add_notification("✋ web needs you", "attention")
    assert storage.ccc_events_after(0)[-1] == {**storage.ccc_events_after(0)[-1], "name": "notification",
                                               "data": {"id": found, "category": "attention",
                                                        "text": "✋ web needs you"}}


def test_approval_waiting(storage):
    queue = storage.create_queue("web", "/projekty/web", "s1")
    _listen(storage, on="approval.waiting")

    events = []
    original = storage.add_ccc_event

    def keep(name, data, chain):
        events.append((name, data))
        found = original(name, data, chain)
        storage.decide_permission_request(data["request_id"], True)
        return found

    storage.add_ccc_event = keep
    result = permission_mcp.decide(storage, queue.id, "Bash", {"command": "ls"}, poll=0.01)
    assert result["behavior"] == "allow"
    name, data = events[0]
    assert name == "approval.waiting" and data["tool"] == "Bash" and data["input"] == '{"command": "ls"}'
    assert data["conversation"] == "web" and data["request_id"] > 0


def test_limit_hit_and_reset(storage, monkeypatch):
    _listen(storage, on="limit.*")
    queue = storage.create_queue("web", "/projekty/web", "s1")
    runtime = QueueRuntime(storage, queue, None)
    runtime._hold_for_limit(queue, datetime.now() + timedelta(hours=2))
    runtime._hold_for_limit(storage.get_queue(queue.id), datetime.now() + timedelta(hours=2))  # the same wait
    weekly = storage.create_queue("api", "/projekty/api", "s2", auto_continue=False)
    runtime._hold_for_limit(weekly, datetime.now() + timedelta(days=3))
    hits = [e["data"] for e in storage.ccc_events_after(0) if e["name"] == "limit.hit"]
    assert [(h["conversation"], h["window"], h["waits"]) for h in hits] == [("web", "5h", "auto"),
                                                                           ("api", "week", "you")]


def test_task_failed(storage):
    _listen(storage, on="task.failed")
    queue = storage.create_queue("web", "/projekty/web", "s1")
    item = storage.add_queue_item(queue.id, "build it")
    QueueRuntime(storage, queue, None)._fail_item(queue, item, "exit 1")
    data = storage.ccc_events_after(0)[-1]["data"]
    assert data == {"conversation_id": queue.id, "conversation": "web", "folder": "/projekty/web",
                    "item_id": item.id, "prompt": "build it", "error": "exit 1"}


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    for args in (("init", "-q"), ("config", "user.email", "user@user.abc"), ("config", "user.name", "User")):
        _git(path, *args)
    (path / "a.txt").write_text("one\n")
    _git(path, "add", ".")
    _git(path, "commit", "-qm", "init")
    return path


def test_worktree_created_and_removed(storage, repo):
    _listen(storage, on="worktree.*")
    watcher = ccc_events.Watcher()
    watcher.tick(storage)
    queue = start_conversation(storage, str(repo), DEFAULT_SELECTION, name="login", worktree=True,
                               interactive=False)
    created = storage.ccc_events_after(0)[-1]
    assert created["name"] == "worktree.created"
    assert created["data"] == {"path": queue.project_path, "branch": "worktree-login", "repo": str(repo),
                               "conversation_id": queue.id, "conversation": "login"}
    watcher.tick(storage)
    _git(repo, "worktree", "remove", "--force", queue.project_path)
    watcher.tick(storage)
    removed = storage.ccc_events_after(0)[-1]
    assert removed["name"] == "worktree.removed" and removed["data"] == created["data"]
    watcher.tick(storage)
    assert _names(storage).count("worktree.removed") == 1


def test_no_worktree_event_without_a_worktree(storage, repo):
    _listen(storage, on="worktree.*")
    start_conversation(storage, str(repo), DEFAULT_SELECTION, name="plain", interactive=False)
    assert "worktree.created" not in _names(storage)


def test_tile_state(storage, monkeypatch):
    from ccc import tile_cli

    rows = [{"id": 1, "board": 2, "board_name": "work", "kind": "shell", "folder": "/projekty/web",
             "agent": None}]
    monkeypatch.setattr(tile_cli, "tiles", lambda storage: [dict(r) for r in rows])
    watcher = ccc_events.Watcher()
    watcher.tick(storage)  # nobody listens: not even looked at
    assert watcher.tiles is None
    _listen(storage, on="tile.state")
    watcher.tick(storage)
    rows[0]["agent"] = {"name": "claude", "state": "working"}
    watcher.tick(storage)
    watcher.tick(storage)
    rows[0]["agent"] = {"name": "claude", "state": "blocked"}
    watcher.tick(storage)
    data = [e["data"] for e in storage.ccc_events_after(0) if e["name"] == "tile.state"]
    assert [(d["previous"], d["state"]) for d in data] == [("none", "working"), ("working", "blocked")]
    assert data[1] == {"tile": 1, "board_id": 2, "board": "work", "folder": "/projekty/web", "state": "blocked",
                       "previous": "working", "agent": "claude"}


def test_ccc_started_and_updated(storage):
    _listen(storage, on="ccc.*")
    ccc_events.daemon_started(storage, "1.2.0")
    ccc_events.daemon_started(storage, "1.2.0")
    ccc_events.daemon_started(storage, "1.3.0")
    events = [(e["name"], e["data"]) for e in storage.ccc_events_after(0)]
    assert events == [("ccc.started", {"version": "1.2.0"}), ("ccc.started", {"version": "1.2.0"}),
                      ("ccc.started", {"version": "1.3.0"}),
                      ("ccc.updated", {"version": "1.3.0", "previous": "1.2.0"})]


def test_emit_never_breaks_what_ccc_was_doing(storage, monkeypatch):
    def broken(*args):
        raise OSError("disk full")

    monkeypatch.setattr(storage, "add_ccc_event", broken)
    queue = storage.create_queue("web", "/projekty/web", "s1")
    assert queue.name == "web"


def test_old_events_are_not_kept_forever(storage, monkeypatch):
    monkeypatch.setattr(Storage, "CCC_EVENTS_KEEP", 3)
    _listen(storage, on="notification")
    for i in range(5):
        storage.add_notification(f"n{i}")
    assert [e["data"]["text"] for e in storage.ccc_events_after(0)] == ["n2", "n3", "n4"]
    assert QueueStatus  # imported for the runtime's sake


# --- workflows from a git repository (ccc workflow install / update) ---

import argparse  # noqa: E402
import json  # noqa: E402

from ccc import pipeline_install, pipeline_secrets, pipelines_cli  # noqa: E402


@pytest.fixture
def shared(tmp_path, monkeypatch):
    """A repository of workflows: a README and workflows/ with two of them and a file that isn't one."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    path = tmp_path / "shared"
    (path / "workflows").mkdir(parents=True)
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "user@user.abc"),
                 ("config", "user.name", "User")):
        _git(path, *args)
    (path / "README.md").write_text("Workflows\n")
    (path / "workflows" / "bootstrap.ccc-workflow.json").write_text(json.dumps({
        "name": "bootstrap", "triggers": [{"type": "ccc", "on": "worktree.created"}],
        "nodes": [{"id": "deps", "type": "shell", "command": "npm ci", "folder": "{{event.path}}"}]}))
    (path / "workflows" / "ping.json").write_text(json.dumps({
        "name": "ping", "nodes": [{"id": "hook", "type": "http", "method": "POST",
                                   "url": "https://git.example.ts.net/hook?key={{secrets.PING_KEY}}"}]}))
    (path / "workflows" / "broken.json").write_text("{ not json")
    _git(path, "add", ".")
    _git(path, "commit", "-qm", "init")
    return path


def _cli(storage, *argv):
    parser = argparse.ArgumentParser()
    pipelines_cli.add_parser(parser.add_subparsers(dest="command"))
    return pipelines_cli.run(storage, parser.parse_args(["workflow", *argv]))


def test_split_source():
    assert pipeline_install.split_source("https://git.example.ts.net/nekdo/proj#v1.2") == (
        "https://git.example.ts.net/nekdo/proj", "v1.2")
    assert pipeline_install.split_source("file:///srv/proj") == ("file:///srv/proj", "")
    home = str(Path.home())
    assert pipeline_install.split_source("file://~/projekty/flows") == (f"file://{home}/projekty/flows", "")
    assert pipeline_install.split_source("~/projekty/flows#main") == (f"{home}/projekty/flows", "main")
    assert pipeline_install.origin_text({"url": f"file://{home}/projekty/flows", "ref": "", "commit": "1a2b3c4d5e"}) \
        == "file://~/projekty/flows @ 1a2b3c4"
    for wrong in ("", "--upload-pack=x", "ext::sh -c x", "https://x/y#--force", "nekdo/proj"):
        with pytest.raises(ValueError):
            pipeline_install.split_source(wrong)


def test_install_shows_first_and_saves_nothing_without_yes(storage, shared, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert _cli(storage, "install", f"file://{shared}") == 1
    out = capsys.readouterr().out
    assert "npm ci" in out and "https://git.example.ts.net/hook" in out  # what it runs and where it connects
    assert "PING_KEY (not set)" in out and "broken.json: not a workflow" in out
    assert storage.list_pipelines() == []


def test_install_saves_them_off_with_their_origin(storage, shared, capsys):
    assert _cli(storage, "install", f"file://{shared}", "--yes") == 0
    out = capsys.readouterr().out
    assert "Installed: bootstrap (off), ping (off)" in out and "PING_KEY" in out
    assert [(p.name, p.enabled) for p in storage.list_pipelines()] == [("bootstrap", False), ("ping", False)]
    origin = storage.pipeline_origin("ping")
    commit = _git(shared, "rev-parse", "HEAD")
    assert origin == {**origin, "url": f"file://{shared}", "ref": "", "path": "", "file": "workflows/ping.json",
                      "commit": commit}
    _cli(storage, "list")
    assert f"from file://{shared} @ {commit[:7]}" in capsys.readouterr().out
    pipeline_secrets.set_secret("PING_KEY", "k")
    assert pipeline_install.missing_secrets(storage.find_pipeline("ping").definition) == []


def test_installing_again_keeps_what_is_on(storage, shared, capsys):
    _cli(storage, "install", f"file://{shared}", "--yes")
    pipelines.set_enabled(storage, "bootstrap", True)
    assert _cli(storage, "install", f"file://{shared}", "--yes") == 0
    assert "bootstrap (on), ping (off)" in capsys.readouterr().out
    assert storage.find_pipeline("bootstrap").enabled and not storage.find_pipeline("ping").enabled


def test_install_never_overwrites_a_workflow_of_yours(storage, shared, capsys):
    pipelines.save(storage, {"name": "ping", "nodes": [{"id": "a", "type": "shell", "command": "true"}]})
    assert _cli(storage, "install", f"file://{shared}", "--yes") == 1 and "--replace" in capsys.readouterr().out
    assert storage.find_pipeline("ping").definition["nodes"][0]["type"] == "shell"
    assert _cli(storage, "install", f"file://{shared}", "--yes", "--replace") == 0
    assert storage.find_pipeline("ping").definition["nodes"][0]["type"] == "http"


def test_install_a_ref_and_a_folder(storage, shared, capsys):
    first = _git(shared, "rev-parse", "HEAD")
    (shared / "workflows" / "ping.json").write_text(json.dumps({
        "name": "ping", "nodes": [{"id": "hook", "type": "shell", "command": "echo two"}]}))
    _git(shared, "commit", "-qam", "two")
    assert _cli(storage, "install", f"file://{shared}#{first}", "--path", "workflows", "--yes") == 0
    assert storage.find_pipeline("ping").definition["nodes"][0]["type"] == "http"
    assert storage.pipeline_origin("ping")["ref"] == first and storage.pipeline_origin("ping")["path"] == "workflows"
    assert _cli(storage, "install", f"file://{shared}", "--path", "../..", "--yes") == 1 and "no folder" in capsys.readouterr().out
    assert _cli(storage, "install", f"file://{shared}#no-such-branch", "--yes") == 1 and "Can't get" in capsys.readouterr().out


def test_update_shows_the_change_and_takes_it_with_yes(storage, shared, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    _cli(storage, "install", f"file://{shared}", "--yes")
    pipelines.set_enabled(storage, "bootstrap", True)
    capsys.readouterr()
    assert _cli(storage, "update", "bootstrap") == 0
    assert "is up to date" in capsys.readouterr().out
    (shared / "workflows" / "bootstrap.ccc-workflow.json").write_text(json.dumps({
        "name": "bootstrap", "triggers": [{"type": "ccc", "on": "worktree.created"}],
        "nodes": [{"id": "deps", "type": "shell", "command": "pnpm install", "folder": "{{event.path}}"}]}))
    _git(shared, "commit", "-qam", "pnpm")
    assert _cli(storage, "update", "bootstrap") == 1
    out = capsys.readouterr().out
    changed = [line for line in out.splitlines() if line[:1] in "-+" and '"command"' in line]
    assert [(line[0], line.split(":", 1)[1].strip()) for line in changed] == [("-", '"npm ci",'),
                                                                               ("+", '"pnpm install",')]
    assert storage.find_pipeline("bootstrap").definition["nodes"][0]["command"] == "npm ci"
    assert _cli(storage, "update", "bootstrap", "--yes") == 0
    pipeline = storage.find_pipeline("bootstrap")
    assert pipeline.definition["nodes"][0]["command"] == "pnpm install" and pipeline.enabled  # stays on
    assert storage.pipeline_origin("bootstrap")["commit"] == _git(shared, "rev-parse", "HEAD")


def test_update_only_what_came_from_git(storage, capsys):
    pipelines.save(storage, {"name": "mine", "nodes": [{"id": "a", "type": "shell", "command": "true"}]})
    assert _cli(storage, "update", "mine") == 1 and "wasn't installed from git" in capsys.readouterr().out


def test_deleting_a_workflow_forgets_its_origin(storage, shared):
    _cli(storage, "install", f"file://{shared}", "--yes")
    storage.delete_pipeline("ping")
    assert storage.pipeline_origin("ping") is None
