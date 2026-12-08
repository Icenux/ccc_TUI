"""Events and composing workflows (#396): webhooks, new items at an address (GitHub, Forgejo, any JSON list),
changed files, ended tasks of conversations, ended runs of other workflows — and the nodes approval,
conversation, workflow and wait."""
import argparse
import asyncio
import json
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from ccc import pipeline_events, pipelines, pipelines_cli
from ccc.models import ItemStatus, PipelineStatus, PromptRun, RunStatus
from ccc.storage import Storage


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setenv("CCC_SECRETS_FILE", str(tmp_path / "secrets.json"))
    return Storage(tmp_path / "history.db")


def _flow(name="flow", triggers=None, nodes=None, **extra):
    return {"name": name, "triggers": triggers or [{"type": "manual"}],
            "nodes": nodes or [{"id": "a", "type": "shell", "command": "true"}], **extra}


def _execute(storage, run, **executors):
    return asyncio.run(pipelines.execute(storage, run, pipelines.Executors(poll=0.02, **executors), {}, poll=0.02))


# --- triggers ---


@pytest.mark.parametrize("trigger, message", [
    ({"type": "github", "repo": "nope"}, "owner/name"),
    ({"type": "github", "repo": "a/b", "what": "commits"}, "issues or pulls"),
    ({"type": "forgejo", "repo": "a/b", "server": "git.example.ts.net"}, "server"),
    ({"type": "poll"}, "url"),
    ({"type": "file"}, "path"),
    ({"type": "workflow", "workflow": "flow"}, "start itself"),
    ({"type": "conversation", "on": "sometimes"}, "done, error or any"),
])
def test_a_wrong_event_trigger_says_what_is_wrong(trigger, message):
    with pytest.raises(ValueError, match=message):
        pipelines.validate(_flow(triggers=[trigger]))


def test_event_triggers_get_their_defaults():
    clean = pipelines.validate(_flow(triggers=[{"type": "github", "repo": "nekdo/proj"}, {"type": "webhook"},
                                               {"type": "file", "path": "~/projekty"}]))
    assert clean["triggers"][0] == {"type": "github", "repo": "nekdo/proj", "what": "issues", "token_secret": "",
                                    "every": 5}
    assert clean["triggers"][2]["every"] == 60
    assert pipelines.watches(clean)


def test_event_values_are_usable_in_nodes(storage):
    pipelines.save(storage, _flow(nodes=[{"id": "a", "type": "shell", "command": "printf %s {{event.body.who | quote}}"}]))
    run = pipelines.start(storage, "flow", here=True, event={"body": {"who": "me"}})
    finished = _execute(storage, run)
    assert finished.status == PipelineStatus.SUCCEEDED
    assert json.loads(storage.node_runs(run.id)[0].output)["stdout"] == "me"


# --- webhooks ---


def test_a_webhook_needs_its_own_token_and_starts_a_run_with_the_body(storage):
    pipelines.save(storage, _flow(triggers=[{"type": "webhook"}], inputs={"who": {"default": "x"}}))
    with pytest.raises(pipeline_events.WebhookRefused) as refused:
        pipeline_events.webhook_run(storage, "flow", "anything", b"{}", {}, {})
    assert refused.value.status == 404  # no token made yet
    token = pipeline_events.new_webhook_token(storage, "flow")
    assert token not in json.dumps(storage.get_trigger_state("flow", -1))  # only its hash
    with pytest.raises(pipeline_events.WebhookRefused) as refused:
        pipeline_events.webhook_run(storage, "flow", "wrong", b"{}", {}, {})
    assert refused.value.status == 403
    run = pipeline_events.webhook_run(storage, "flow", token, b'{"who": "hook", "n": 3}',
                                      {"X-CCC-Token": token, "X-Event": "push"}, {"token": token, "a": "1"})
    assert run.trigger == "webhook" and run.input == {"who": "hook"}
    assert run.event["body"] == {"who": "hook", "n": 3} and run.event["query"] == {"a": "1"}
    assert "x-ccc-token" not in run.event["headers"] and run.event["headers"]["x-event"] == "push"
    pipelines.set_enabled(storage, "flow", False)
    with pytest.raises(pipeline_events.WebhookRefused) as refused:
        pipeline_events.webhook_run(storage, "flow", token, b"{}", {}, {})
    assert refused.value.status == 409


def test_the_api_takes_a_webhook_without_a_device_token(storage, tmp_path):
    from ccc import api

    pipelines.save(storage, _flow(triggers=[{"type": "webhook"}]))
    token = pipeline_events.new_webhook_token(storage, "flow")
    server = api.make_server(storage, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        import urllib.error
        import urllib.request

        url = f"http://127.0.0.1:{server.server_address[1]}/api/v1/hooks/flow"
        request = urllib.request.Request(url, data=b'{"x": 1}', method="POST", headers={"X-CCC-Token": token})
        with urllib.request.urlopen(request, timeout=10) as response:
            assert response.status == 202 and "run" in json.loads(response.read())
        bad = urllib.request.Request(url, data=b"{}", method="POST", headers={"X-CCC-Token": "wrong"})
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(bad, timeout=10)
        assert error.value.code == 403
    finally:
        server.shutdown()
    [run] = storage.list_pipeline_runs("flow")
    assert run.event["body"] == {"x": 1}


# --- watching ---


class _Feed:
    """A local server answering a JSON list that tests change."""

    def __init__(self):
        self.items = []
        feed = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                payload = json.dumps({"data": feed.items}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/items"


def test_a_poll_starts_a_run_per_new_item_after_its_first_look(storage):
    feed = _Feed()
    try:
        feed.items = [{"id": 1, "title": "old"}]
        pipelines.save(storage, _flow(triggers=[{"type": "poll", "url": feed.url, "items": "data", "every": 1}]))
        now = datetime(2026, 12, 8, 9, 0)
        assert asyncio.run(pipeline_events.fire(storage, now)) == []  # what was there isn't news
        feed.items = [{"id": 3, "title": "newest"}, {"id": 2, "title": "new"}, {"id": 1, "title": "old"}]
        assert asyncio.run(pipeline_events.fire(storage, now + timedelta(seconds=30))) == []  # not due yet
        runs = asyncio.run(pipeline_events.fire(storage, now + timedelta(minutes=1)))
        assert [r.event["item"]["title"] for r in runs] == ["new", "newest"]
        assert asyncio.run(pipeline_events.fire(storage, now + timedelta(minutes=2))) == []
    finally:
        feed.server.shutdown()


def test_github_issues_leave_out_pull_requests(monkeypatch):
    answer = [{"id": 2, "title": "a PR", "pull_request": {}}, {"id": 1, "title": "an issue"}]
    seen = {}

    def fake(method, url, headers, data, timeout):
        seen.update(url=url, headers=headers)
        return 200, {}, json.dumps(answer).encode()

    monkeypatch.setattr(pipelines, "_http_request", fake)
    trigger = pipeline_events.validate_trigger({"type": "github", "repo": "nekdo/proj"}, "x")
    events, state = pipeline_events.check_poll(trigger, {"seen": []})
    assert [e["item"]["title"] for e in events] == ["an issue"]
    assert "api.github.com/repos/nekdo/proj/issues" in seen["url"]


def test_a_changed_file_starts_a_run(storage, tmp_path):
    folder = tmp_path / "watched"
    folder.mkdir()
    (folder / "a.txt").write_text("1")
    trigger = pipeline_events.validate_trigger({"type": "file", "path": str(folder)}, "x")
    events, state = pipeline_events.check_file(trigger, {})
    assert events == []
    (folder / "b.txt").write_text("2")
    events, state = pipeline_events.check_file(trigger, state)
    assert events == [{"path": str(folder), "changed": ["b.txt"]}]
    assert pipeline_events.check_file(trigger, state)[0] == []


def _task_run(storage, queue_id, status=RunStatus.SUCCESS, text="ok"):
    now = datetime.now()
    return storage.insert_prompt_run(PromptRun(id=0, queue_id=queue_id, queue_item_id=None, prompt_text="do it",
                                               started_at=now, finished_at=now, status=status, result_text=text))


def test_an_ended_task_of_a_conversation_starts_a_run(storage):
    shop = storage.create_queue("shop", "/tmp/shop", "sess-1")
    other = storage.create_queue("other", "/tmp/other", "sess-2")
    trigger = pipeline_events.validate_trigger({"type": "conversation", "conversation": "shop"}, "x")
    events, state = pipeline_events.check_conversation(storage, trigger, {})
    assert events == []
    _task_run(storage, shop.id, text="built")
    _task_run(storage, other.id)
    _task_run(storage, shop.id, RunStatus.ERROR)
    events, state = pipeline_events.check_conversation(storage, trigger, state)
    assert [(e["conversation"], e["text"]) for e in events] == [("shop", "built")]


def test_an_ended_run_of_another_workflow_starts_a_run(storage):
    pipelines.save(storage, _flow("first"))
    pipelines.save(storage, _flow("second", triggers=[{"type": "workflow", "workflow": "first"}]))
    assert asyncio.run(pipeline_events.fire(storage)) == []
    _execute(storage, pipelines.start(storage, "first", here=True))
    [run] = asyncio.run(pipeline_events.fire(storage))
    assert run.pipeline == "second" and run.event["workflow"] == "first" and run.event["status"] == "succeeded"


def test_a_workflow_that_is_off_watches_nothing(storage, tmp_path):
    (tmp_path / "f").write_text("1")
    pipelines.save(storage, _flow(triggers=[{"type": "file", "path": str(tmp_path / "f"), "every": 10}]))
    pipelines.set_enabled(storage, "flow", False)
    asyncio.run(pipeline_events.fire(storage))
    assert storage.get_trigger_state("flow", 0) == {}


# --- nodes ---


def test_an_approval_waits_and_goes_on_when_approved(storage):
    pipelines.save(storage, _flow(nodes=[{"id": "ok", "type": "approval", "text": "Deploy?"},
                                         {"id": "b", "type": "shell", "command": "printf %s {{ok.note | quote}}",
                                          "after": ["ok"]}]))
    run = pipelines.start(storage, "flow", here=True)

    async def go():
        task = asyncio.create_task(pipelines.execute(storage, run, pipelines.Executors(poll=0.02), {}, poll=0.02))
        for _ in range(100):
            await asyncio.sleep(0.02)
            if pipelines.waiting_node(storage, run.id):
                break
        assert pipelines.answer(storage, run.id, True, "go") == "ok"
        return await task

    finished = asyncio.run(go())
    assert finished.status == PipelineStatus.SUCCEEDED
    assert json.loads([n for n in storage.node_runs(run.id) if n.node == "b"][0].output)["stdout"] == "go"


def test_a_rejected_approval_fails_the_node(storage):
    pipelines.save(storage, _flow(nodes=[{"id": "ok", "type": "approval", "text": "Deploy?"}]))
    run = pipelines.start(storage, "flow", here=True)

    async def go():
        task = asyncio.create_task(pipelines.execute(storage, run, pipelines.Executors(poll=0.02), {}, poll=0.02))
        while not pipelines.waiting_node(storage, run.id):
            await asyncio.sleep(0.02)
        pipelines.answer(storage, run.id, False, "not today")
        return await task

    finished = asyncio.run(go())
    assert finished.status == PipelineStatus.FAILED and "Rejected: not today" in finished.error


def test_a_conversation_node_queues_a_task_and_waits_for_its_answer(storage):
    queue = storage.create_queue("shop", "/tmp/shop", "sess-1")
    pipelines.save(storage, _flow(nodes=[{"id": "ask", "type": "conversation", "conversation": "shop",
                                          "prompt": "Add tests"}]))
    run = pipelines.start(storage, "flow", here=True)

    async def go():
        task = asyncio.create_task(pipelines.execute(storage, run, pipelines.Executors(poll=0.02), {}, poll=0.02))
        while not storage.list_pending_items(queue.id):
            await asyncio.sleep(0.02)
        [item] = storage.list_pending_items(queue.id)
        assert item.prompt_text == "Add tests"
        now = datetime.now()
        storage.insert_prompt_run(PromptRun(id=0, queue_id=queue.id, queue_item_id=item.id, prompt_text="Add tests",
                                            started_at=now, finished_at=now, status=RunStatus.SUCCESS,
                                            result_text="Tests added."))
        storage.set_item_status(item.id, ItemStatus.DONE)
        return await task

    finished = asyncio.run(go())
    assert finished.status == PipelineStatus.SUCCEEDED, finished.error
    output = json.loads(storage.node_runs(run.id)[0].output)
    assert output == {"status": "done", "text": "Tests added.", "conversation": "shop"}


def test_a_workflow_node_runs_another_workflow_and_gives_back_its_outputs(storage):
    pipelines.save(storage, _flow("child", inputs={"x": {"default": ""}},
                                  nodes=[{"id": "say", "type": "shell", "command": "printf %s {{input.x | quote}}"}]))
    pipelines.save(storage, _flow("parent", nodes=[{"id": "sub", "type": "workflow", "workflow": "child",
                                                    "inputs": {"x": "hi"}}]))
    finished = _execute(storage, pipelines.start(storage, "parent", here=True))
    assert finished.status == PipelineStatus.SUCCEEDED, finished.error
    output = json.loads(storage.node_runs(finished.id)[0].output)
    assert output["outputs"]["say"]["stdout"] == "hi"
    child = storage.find_pipeline_run(output["run"])
    assert child.trigger == "workflow" and child.event["parent_run"] == finished.id


def test_a_workflow_running_itself_stops_at_the_depth_limit(storage):
    pipelines.save(storage, _flow("loop", nodes=[{"id": "again", "type": "workflow", "workflow": "loop"}]))
    finished = _execute(storage, pipelines.start(storage, "loop", here=True))
    assert finished.status == PipelineStatus.FAILED and "deeper than 5" in finished.error


def test_a_wait_node_waits(storage):
    with pytest.raises(ValueError, match="seconds"):
        pipelines.validate(_flow(nodes=[{"id": "w", "type": "wait"}]))
    pipelines.save(storage, _flow(nodes=[{"id": "w", "type": "wait", "seconds": 1}]))
    finished = _execute(storage, pipelines.start(storage, "flow", here=True))
    assert finished.status == PipelineStatus.SUCCEEDED
    assert json.loads(storage.node_runs(finished.id)[0].output) == {"waited": 1}


# --- ccc workflow ---


def _cli(*argv):
    parser = argparse.ArgumentParser()
    pipelines_cli.add_parser(parser.add_subparsers(dest="command"))
    return parser.parse_args(["workflow", *argv])


def test_cli_webhook_shows_a_new_token_once(storage, capsys):
    pipelines.save(storage, _flow(triggers=[{"type": "webhook"}]))
    assert pipelines_cli.run(storage, _cli("webhook", "flow")) == 0
    out = capsys.readouterr().out
    assert "/api/v1/hooks/flow" in out and "X-CCC-Token" in out
    assert pipelines_cli.run(storage, _cli("webhook", "flow")) == 0
    assert "--new" in capsys.readouterr().out  # not shown again
    pipelines.save(storage, _flow("plain"))
    assert pipelines_cli.run(storage, _cli("webhook", "plain")) == 1


def test_cli_approve_answers_the_waiting_node(storage):
    pipelines.save(storage, _flow())
    run = pipelines.start(storage, "flow", here=True)
    record = storage.add_node_run(run.id, "a", "approval", 1)
    storage.set_node_run_status(record, "waiting")
    assert pipelines_cli.run(storage, _cli("approve", str(run.id), "--note", "yes")) == 0
    assert storage.find_node_run(record).status == "approved"
    assert pipelines_cli.run(storage, _cli("reject", str(run.id))) == 1  # nothing waits now


# --- the Workflow tab ---


@pytest.fixture
def tui(monkeypatch, tmp_path):
    monkeypatch.setattr("ccc.tui.session_picker.discover_sessions", lambda: [])
    monkeypatch.setattr("ccc.tui.analytics.get_pro_usage", lambda: None)


@pytest.mark.asyncio
async def test_the_editor_takes_events_one_per_line(storage, tui, tmp_path):
    from textual.widgets import TextArea

    from ccc.tui.app import CCContinueApp
    from ccc.tui.workflow_edit import WorkflowEditModal

    pipelines.save(storage, _flow())
    app = CCContinueApp(str(tmp_path / "history.db"))
    async with app.run_test(size=(160, 60)) as pilot:
        await pilot.pause()
        await pilot.press("W")
        await pilot.pause()
        await pilot.press("e")
        await pilot.pause()
        editor = app.screen
        assert isinstance(editor, WorkflowEditModal)
        editor.query_one("#edit-events", TextArea).text = '{"type": "webhook"}\nnot json'
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert "line 2: not JSON" in str(editor.query_one("#edit-error").render())
        editor.query_one("#edit-events", TextArea).text = '{"type": "webhook"}\n{"type": "github", "repo": "a/b"}'
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert not isinstance(app.screen, WorkflowEditModal)
    assert [t["type"] for t in storage.find_pipeline("flow").definition["triggers"]] == ["manual", "webhook", "github"]


@pytest.mark.asyncio
async def test_a_waiting_run_is_approved_in_its_window(storage, tui, tmp_path):
    from textual.widgets import Button

    from ccc.tui.app import CCContinueApp
    from ccc.tui.workflows_page import RunModal

    pipelines.save(storage, _flow())
    run = pipelines.start(storage, "flow", here=True)
    record = storage.add_node_run(run.id, "a", "approval", 1)
    storage.set_node_run_status(record, "waiting")
    app = CCContinueApp(str(tmp_path / "history.db"))
    async with app.run_test(size=(150, 50)) as pilot:
        await pilot.pause()
        app.push_screen(RunModal(storage, run.id))
        await pilot.pause()
        assert app.screen.query_one("#run-approve", Button).display
        await pilot.press("p")
        await pilot.pause()
    assert storage.find_node_run(record).status == "approved"


@pytest.mark.asyncio
async def test_u_makes_a_webhook_token_and_shows_it(storage, tui, tmp_path):
    from ccc.tui.app import CCContinueApp
    from ccc.tui.layout import ConfirmModal

    pipelines.save(storage, _flow(triggers=[{"type": "webhook"}]))
    app = CCContinueApp(str(tmp_path / "history.db"))
    async with app.run_test(size=(150, 50)) as pilot:
        await pilot.pause()
        await pilot.press("W")
        await pilot.pause()
        await pilot.press("u")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmModal)
        await pilot.press("y")
        await pilot.pause()
        text = str(app.screen.query_one("#confirm-text").render())
        assert "/api/v1/hooks/flow" in text and "X-CCC-Token" in text
    assert pipeline_events.has_webhook_token(storage, "flow")
