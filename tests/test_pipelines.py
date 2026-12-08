"""Workflows (#222, ccc.pipelines): definitions, the graph a run walks
(parallel, branches, merge), retries, errors, secrets, schedules, the
daemon's tick and `ccc workflow`."""
import argparse
import asyncio
import json
import os
import stat
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from ccc import pipeline_secrets, pipelines, pipelines_cli
from ccc.models import PipelineStatus
from ccc.storage import Storage


@pytest.fixture
def storage(tmp_path):
    return Storage(tmp_path / "history.db")


@pytest.fixture(autouse=True)
def secrets_file(tmp_path, monkeypatch):
    monkeypatch.setenv("CCC_SECRETS_FILE", str(tmp_path / "secrets.json"))
    pipelines._running.clear()
    yield
    pipelines._running.clear()


def _flow(*nodes, **extra) -> dict:
    return {"name": "flow", "nodes": list(nodes), **extra}


def _shell(node_id, command, **extra) -> dict:
    return {"id": node_id, "type": "shell", "command": command, **extra}


def _run(storage, definition, values=None, executors=None, secrets=None):
    pipelines.save(storage, definition)
    run = pipelines.start(storage, definition["name"], values, here=True)
    return asyncio.run(pipelines.execute(storage, run, executors or pipelines.Executors(), secrets or {}, poll=0.05))


def _nodes(storage, run) -> dict[str, list]:
    found: dict[str, list] = {}
    for node in storage.node_runs(run.id):
        found.setdefault(node.node, []).append(node)
    return found


# --- definitions ---


def test_a_definition_gets_its_defaults():
    clean = pipelines.validate(_flow(_shell("a", "true")))
    assert clean["triggers"] == [{"type": "manual"}] and clean["concurrency"] == 1 and clean["inputs"] == {}
    node = clean["nodes"][0]
    assert (node["after"], node["timeout"], node["retries"], node["continue_on_error"]) == ([], 600, 0, False)


@pytest.mark.parametrize("definition, message", [
    (_flow(), "list of nodes"),
    (_flow(_shell("a", "true"), _shell("a", "true")), "Two nodes"),
    (_flow(_shell("input", "true")), "id"),
    (_flow({"id": "a", "type": "teleport"}), "type"),
    (_flow(_shell("a", "true", after=["b"])), "isn't a node"),
    (_flow(_shell("a", "true", after=["b"]), _shell("b", "true", after=["a"])), "circle"),
    (_flow(_shell("a", "true"), _shell("b", "true", after=["a.true"])), "only an “if” node"),
    (_flow(_shell("a", "echo {{b.stdout}}"), _shell("b", "true")), "doesn't wait for “b”"),
    (_flow(_shell("a", "echo {{nope.x}}")), "there's no node “nope”"),
    (_flow(_shell("a", "")), "can't be empty"),
    (_flow(_shell("a", "true", timeout=0)), "whole number"),
    (_flow(_shell("a", "true"), triggers=[{"type": "schedule", "cron": "nonsense"}]), "5 fields"),
    ({"name": "../x", "nodes": [_shell("a", "true")]}, "name"),
    ({"name": "h", "steps": [{"type": "code"}]}, "Hooks template"),
])
def test_a_wrong_definition_says_what_is_wrong(definition, message):
    with pytest.raises(ValueError, match=message):
        pipelines.validate(definition)


def test_describe_lists_the_nodes_in_the_order_they_can_run():
    definition = pipelines.validate(_flow(_shell("b", "true", after=["a"]), _shell("a", "true")))
    assert pipelines.describe(definition) == "a (shell) → b (shell)"


def test_details_show_commands_urls_and_prompts():
    definition = pipelines.validate(_flow(
        _shell("a", "rm -rf ~/projects"),
        {"id": "h", "type": "http", "url": "https://example.com/x", "headers": {"X-Key": "{{secrets.K}}"}},
        {"id": "ai", "type": "ai", "prompt": "Delete everything", "after": ["a"]},
    ))
    text = pipelines.details(definition)
    assert "rm -rf ~/projects" in text and "https://example.com/x" in text and "Delete everything" in text
    assert "headers.X-Key: {{secrets.K}}" in text


# --- runs ---


def test_nodes_pass_outputs_and_inputs_along(storage):
    run = _run(storage, _flow(
        _shell("a", "printf %s {{input.who | quote}}"),
        _shell("b", "printf '%s!' {{a.stdout | quote}}", after=["a"]),
        inputs={"who": {"default": "world"}},
    ), {"who": "it's me"})
    assert run.status == PipelineStatus.SUCCEEDED
    [b] = _nodes(storage, run)["b"]
    assert json.loads(b.output)["stdout"] == "it's me!"


def test_independent_nodes_run_in_parallel(storage):
    started, both = [], asyncio.Event()

    async def slow(node, ctx):
        started.append(node["id"])
        if len(started) == 2:
            both.set()
        await asyncio.wait_for(both.wait(), 2)  # times out unless the other one runs meanwhile
        return {"stdout": node["id"], "stderr": "", "exit_code": 0}

    run = _run(storage, _flow(_shell("a", "x"), _shell("b", "x"), {"id": "m", "type": "merge", "after": ["a", "b"]}),
               executors=pipelines.Executors(shell=slow))
    assert run.status == PipelineStatus.SUCCEEDED
    [merge] = _nodes(storage, run)["m"]
    assert set(json.loads(merge.output)["inputs"]) == {"a", "b"}


@pytest.mark.parametrize("value, ran, skipped", [("yes", "on_true", "on_false"), ("no", "on_false", "on_true")])
def test_an_if_node_takes_one_branch_and_merge_goes_on_with_it(storage, value, ran, skipped):
    run = _run(storage, _flow(
        {"id": "check", "type": "if", "value": value, "op": "equals", "arg": "yes"},
        _shell("on_true", "echo T", after=["check.true"]),
        _shell("on_false", "echo F", after=["check.false"]),
        _shell("after_true", "echo again", after=["on_true"]),
        {"id": "join", "type": "merge", "after": ["on_true", "on_false"]},
    ))
    assert run.status == PipelineStatus.SUCCEEDED
    nodes = _nodes(storage, run)
    assert nodes[ran][0].status == "done" and nodes[skipped][0].status == "skipped"
    assert nodes["after_true"][0].status == ("done" if ran == "on_true" else "skipped")
    assert list(json.loads(nodes["join"][0].output)["inputs"]) == [ran]


def test_a_failed_node_fails_the_run_and_what_waits_for_it_never_runs(storage):
    run = _run(storage, _flow(_shell("a", "echo broken >&2; exit 3"), _shell("b", "true", after=["a"])))
    assert run.status == PipelineStatus.FAILED
    assert "Node “a” failed: Exit code 3: broken" in run.error
    assert "b" not in _nodes(storage, run)


def test_continue_on_error_makes_the_error_the_output(storage):
    run = _run(storage, _flow(_shell("a", "exit 1", continue_on_error=True),
                              _shell("b", "printf %s {{a.error | quote}}", after=["a"])))
    assert run.status == PipelineStatus.SUCCEEDED
    assert "Exit code 1" in json.loads(_nodes(storage, run)["b"][0].output)["stdout"]


def test_a_node_is_retried(storage, tmp_path):
    counter = tmp_path / "n"
    run = _run(storage, _flow(_shell("a", f"echo x >> {counter}; [ $(wc -l < {counter}) -ge 3 ]",
                                     retries=2, retry_delay=0)))
    assert run.status == PipelineStatus.SUCCEEDED
    assert [n.status for n in _nodes(storage, run)["a"]] == ["error", "error", "done"]


def test_a_node_that_takes_too_long_is_killed(storage, tmp_path):
    marker = tmp_path / "still-running"
    run = _run(storage, _flow(_shell("a", f"sleep 5; touch {marker}", timeout=1)))
    assert run.status == PipelineStatus.FAILED and "Timed out after 1 s" in run.error
    assert not marker.exists()


def test_secrets_are_used_but_never_stored(storage):
    run = _run(storage, _flow(_shell("a", "printf 'token=%s' {{secrets.API_KEY}}")), secrets={"API_KEY": "s3cr3t-v4lue"})
    assert run.status == PipelineStatus.SUCCEEDED
    [node] = _nodes(storage, run)["a"]
    assert "s3cr3t-v4lue" not in node.input + node.output
    assert "[redacted]" in node.output


def test_a_reference_to_a_missing_field_is_an_error_of_the_node(storage):
    run = _run(storage, _flow(_shell("a", "true"), _shell("b", "echo {{a.nothing}}", after=["a"])))
    assert run.status == PipelineStatus.FAILED and "there's no “a.nothing”" in run.error


def test_a_stopped_run_ends_its_running_node(storage, tmp_path):
    marker = tmp_path / "finished"
    pipelines.save(storage, _flow(_shell("a", f"sleep 5; touch {marker}")))
    run = pipelines.start(storage, "flow", here=True)

    async def go():
        task = asyncio.create_task(pipelines.execute(storage, run, pipelines.Executors(), {}, poll=0.05))
        await asyncio.sleep(0.3)
        assert pipelines.stop(storage, run.id)
        return await task

    finished = asyncio.run(go())
    assert finished.status == PipelineStatus.STOPPED and not marker.exists()


def test_a_queued_run_stops_at_once(storage):
    pipelines.save(storage, _flow(_shell("a", "true")))
    run = pipelines.start(storage, "flow")
    assert pipelines.stop(storage, run.id)
    assert storage.find_pipeline_run(run.id).status == PipelineStatus.STOPPED
    assert not pipelines.stop(storage, run.id)


def test_an_unknown_input_is_refused(storage):
    pipelines.save(storage, _flow(_shell("a", "true")))
    with pytest.raises(ValueError, match="no input who"):
        pipelines.start(storage, "flow", {"who": "x"})


@pytest.mark.parametrize("op, value, arg, expected", [
    ("contains", "an ERROR here", "ERROR", True), ("not_contains", "fine", "ERROR", True),
    ("matches", "v1.2.3", r"^v\d+", True), ("gt", "10", "9", True), ("lte", "3", "3", True),
    ("empty", "  ", "", True), ("not_empty", "", "", False), ("true", "false", "", False), ("true", "yes", "", True),
])
def test_decide(op, value, arg, expected):
    assert pipelines.decide(op, value, arg) is expected


def test_an_http_node_calls_the_api_with_its_headers_and_json(storage):
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            seen["auth"] = self.headers["Authorization"]
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            payload = json.dumps({"ok": True, "items": [{"title": "first"}]}).encode()
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        run = _run(storage, _flow(
            {"id": "call", "type": "http", "method": "POST", "url": f"http://127.0.0.1:{server.server_port}/x",
             "headers": {"Authorization": "Bearer {{secrets.TOKEN}}"}, "body": {"who": "{{input.who}}"}},
            _shell("use", "printf %s {{call.json.items.0.title | quote}}", after=["call"]),
            inputs={"who": "me"},
        ), secrets={"TOKEN": "abc123def456"})
    finally:
        server.shutdown()
    assert run.status == PipelineStatus.SUCCEEDED
    assert seen == {"auth": "Bearer abc123def456", "body": {"who": "me"}}
    assert json.loads(_nodes(storage, run)["use"][0].output)["stdout"] == "first"


def test_an_ai_node_runs_claude_with_full_permissions_in_its_folder(storage, tmp_path, monkeypatch):
    calls = []

    async def fake_process(argv, cwd, env, stdin, timeout):
        calls.append((argv, cwd))
        return 0, json.dumps({"type": "result", "subtype": "success", "is_error": False,
                              "result": "```json\n{\"n\": 2}\n```", "session_id": "s"}), ""

    monkeypatch.setattr(pipelines, "_process", fake_process)
    run = _run(storage, _flow({"id": "ask", "type": "ai", "prompt": "Count", "model": "sonnet", "json": True,
                               "folder": str(tmp_path)}))
    assert run.status == PipelineStatus.SUCCEEDED, run.error
    [(argv, cwd)] = calls
    assert cwd == str(tmp_path)
    assert argv[argv.index("--permission-mode") + 1] == "bypassPermissions"
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert json.loads(_nodes(storage, run)["ask"][0].output)["json"] == {"n": 2}


# --- schedules and the daemon ---


def test_a_schedule_queues_one_run_however_late_and_sets_the_next(storage):
    now = datetime(2026, 12, 8, 9, 0)
    pipelines.save(storage, _flow(_shell("a", "true"), triggers=[{"type": "schedule", "cron": "0 7 * * *"}]),
                   now=now - timedelta(days=3))
    fired = pipelines.fire_schedules(storage, now)
    assert [r.trigger for r in fired] == ["schedule"]
    assert storage.find_pipeline("flow").next_run_at == datetime(2026, 12, 9, 7, 0)
    assert pipelines.fire_schedules(storage, now) == []


def test_a_disabled_workflow_has_no_next_run(storage):
    pipelines.save(storage, _flow(_shell("a", "true"), triggers=[{"type": "schedule", "cron": "0 7 * * *"}]))
    assert pipelines.set_enabled(storage, "flow", False)
    assert storage.find_pipeline("flow").next_run_at is None
    assert pipelines.fire_schedules(storage, datetime.now() + timedelta(days=2)) == []


def test_tick_starts_queued_runs_up_to_the_concurrency(storage):
    gate = asyncio.Event()

    async def wait_for_gate(node, ctx):
        await gate.wait()
        return {"stdout": "", "stderr": "", "exit_code": 0}

    async def go():
        pipelines.save(storage, _flow(_shell("a", "x"), concurrency=1))
        first, second = pipelines.start(storage, "flow"), pipelines.start(storage, "flow")
        factory = lambda: pipelines.Executors(shell=wait_for_gate)  # noqa: E731
        assert [r.id for r in await pipelines.tick(storage, executors_factory=factory)] == [first.id]
        assert await pipelines.tick(storage, executors_factory=factory) == []  # the first one still runs
        gate.set()
        await pipelines._running[first.id]
        assert [r.id for r in await pipelines.tick(storage, executors_factory=factory)] == [second.id]
        await pipelines._running[second.id]
        return storage.find_pipeline_run(first.id), storage.find_pipeline_run(second.id)

    first, second = asyncio.run(go())
    assert first.status == second.status == PipelineStatus.SUCCEEDED


def test_runs_the_daemon_was_running_end_as_failed_after_a_restart(storage):
    pipelines.save(storage, _flow(_shell("a", "true")))
    run = pipelines.start(storage, "flow", here=True)
    assert pipelines.recover_interrupted(storage) == 1
    assert storage.find_pipeline_run(run.id).status == PipelineStatus.FAILED


# --- secrets ---


def test_secrets_are_kept_in_a_private_file():
    pipeline_secrets.set_secret("API_KEY", "value")
    assert pipeline_secrets.load() == {"API_KEY": "value"} and pipeline_secrets.names() == ["API_KEY"]
    assert stat.S_IMODE(os.stat(pipeline_secrets.path()).st_mode) == 0o600
    assert pipeline_secrets.remove("API_KEY") and not pipeline_secrets.remove("API_KEY")
    with pytest.raises(ValueError):
        pipeline_secrets.set_secret("1bad", "x")


# --- ccc workflow ---


def _cli(*argv):
    parser = argparse.ArgumentParser()
    pipelines_cli.add_parser(parser.add_subparsers(dest="command"))
    return parser.parse_args(["workflow", *argv])


def test_cli_import_shows_everything_and_saves_only_with_yes(storage, tmp_path, capsys):
    path = tmp_path / "hello.ccc-workflow.json"
    path.write_text(json.dumps({"nodes": [_shell("a", "echo hi")]}))
    assert pipelines_cli.run(storage, _cli("import", str(path))) == 1
    out = capsys.readouterr().out
    assert "echo hi" in out and "--yes" in out
    assert storage.find_pipeline("hello") is None
    assert pipelines_cli.run(storage, _cli("import", str(path), "--yes")) == 0
    assert pipelines_cli.run(storage, _cli("import", str(path), "--yes")) == 1  # there already
    assert pipelines_cli.run(storage, _cli("import", str(path), "--yes", "--replace")) == 0
    assert pipelines_cli.run(storage, _cli("export", "hello", str(tmp_path / "out"))) == 0
    assert json.loads((tmp_path / "out" / "hello.ccc-workflow.json").read_text())["name"] == "hello"


def test_cli_run_now_runs_it_here_and_shows_the_nodes(storage, capsys):
    pipelines.save(storage, _flow(_shell("a", "printf %s {{input.x}}"), inputs={"x": {"default": "d"}}))
    assert pipelines_cli.run(storage, _cli("run", "flow", "--now", "-i", "x=given")) == 0
    out = capsys.readouterr().out
    assert "given" in out
    [run] = storage.list_pipeline_runs("flow")
    assert run.status == PipelineStatus.SUCCEEDED
    assert pipelines_cli.run(storage, _cli("run", "flow", "-i", "nope")) == 1


def test_cli_run_queues_it_for_the_daemon(storage, capsys):
    pipelines.save(storage, _flow(_shell("a", "true")))
    assert pipelines_cli.run(storage, _cli("run", "flow")) == 0
    [run] = storage.list_pipeline_runs("flow")
    assert run.status == PipelineStatus.QUEUED
    assert pipelines_cli.run(storage, _cli("stop", str(run.id))) == 0
    assert pipelines_cli.run(storage, _cli("delete", "flow")) == 0
    assert storage.list_pipeline_runs("flow")  # the history stays


def test_cli_secrets_never_print_a_value(storage, capsys, monkeypatch):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("hidden-value\n"))
    assert pipelines_cli.run(storage, _cli("secrets", "set", "TOKEN")) == 0
    assert pipeline_secrets.load() == {"TOKEN": "hidden-value"}
    assert pipelines_cli.run(storage, _cli("secrets", "list")) == 0
    out = capsys.readouterr().out
    assert "TOKEN" in out and "hidden-value" not in out


def test_a_run_can_start_again_from_a_node_taking_over_what_came_before(storage, tmp_path):
    counter = tmp_path / "a-ran"
    definition = _flow(_shell("a", f"echo x >> {counter}; printf first"),
                       _shell("b", "exit {{input.code}}", after=["a"]),
                       _shell("c", "printf '%s-c' {{a.stdout | quote}}", after=["b"]),
                       inputs={"code": {"default": "1"}})
    failed = _run(storage, definition)
    assert failed.status == PipelineStatus.FAILED
    again = pipelines.rerun_from(storage, failed.id, "b")
    assert again.resume["outputs"]["a"]["stdout"] == "first"
    storage.update_pipeline_run(again.id, input={"code": "0"})  # say, the cause was fixed meanwhile
    finished = asyncio.run(pipelines.execute(storage, storage.find_pipeline_run(again.id), pipelines.Executors(), {},
                                             poll=0.05))
    assert finished.status == PipelineStatus.SUCCEEDED
    nodes = _nodes(storage, finished)
    assert nodes["a"][0].status == "reused" and counter.read_text().count("x") == 1  # a didn't run again
    assert json.loads(nodes["c"][0].output)["stdout"] == "first-c"


def test_starting_again_needs_what_came_before(storage):
    failed = _run(storage, _flow(_shell("a", "exit 1"), _shell("b", "true", after=["a"])))
    with pytest.raises(ValueError, match="didn't end"):
        pipelines.rerun_from(storage, failed.id, "b")
    assert pipelines.rerun_from(storage, failed.id, "a").resume["outputs"] == {}
