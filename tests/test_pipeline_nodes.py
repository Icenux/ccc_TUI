"""More nodes for workflows (#397): forge (GitHub / Forgejo actions), file, loop and set."""
import asyncio
import json

import pytest

from ccc import pipelines
from ccc.models import PipelineStatus
from ccc.storage import Storage


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setenv("CCC_SECRETS_FILE", str(tmp_path / "secrets.json"))
    return Storage(tmp_path / "history.db")


def _run(storage, nodes, secrets=None, **extra):
    pipelines.save(storage, {"name": "flow", "nodes": nodes, **extra})
    run = pipelines.start(storage, "flow", here=True)
    finished = asyncio.run(pipelines.execute(storage, run, pipelines.Executors(poll=0.02), secrets or {}, poll=0.02))
    outputs = {}
    for node in storage.node_runs(run.id):
        if node.status == "done":
            outputs[node.node] = json.loads(node.output)
    return finished, outputs


@pytest.mark.parametrize("node, message", [
    ({"id": "f", "type": "forge", "repo": "a/b", "action": "comment"}, "comment needs number, body"),
    ({"id": "f", "type": "forge", "repo": "a/b", "action": "fork"}, "action"),
    ({"id": "f", "type": "forge", "platform": "forgejo", "repo": "a/b", "action": "create_issue", "title": "x"},
     "server"),
    ({"id": "f", "type": "file", "action": "delete", "path": "x"}, "action"),
    ({"id": "l", "type": "loop", "items": "{{input.x}}"}, "the node run for each item"),
    ({"id": "l", "type": "loop", "items": "x", "node": {"type": "merge"}}, "another type"),
    ({"id": "s", "type": "set"}, "values"),
])
def test_a_wrong_node_says_what_is_wrong(node, message):
    with pytest.raises(ValueError, match=message):
        pipelines.validate({"name": "flow", "nodes": [node]})


def test_set_keeps_lists_and_fills_texts(storage):
    finished, out = _run(storage, [
        {"id": "a", "type": "shell", "command": "printf '[1, 2]'"},
        {"id": "s", "type": "set", "after": ["a"], "values": {"raw": "{{a.stdout}}", "text": "got {{a.exit_code}}"}},
    ])
    assert finished.status == PipelineStatus.SUCCEEDED
    assert out["s"] == {"raw": "[1, 2]", "text": "got 0"}


def test_a_loop_runs_its_node_per_item(storage):
    finished, out = _run(storage, [
        {"id": "list", "type": "set", "values": {"names": "{{input.names}}"}},
        {"id": "each", "type": "loop", "after": ["list"], "items": "{{list.names}}", "concurrency": 2,
         "node": {"type": "shell", "command": "printf '%s-%s' {{index}} {{item | quote}}"}},
    ], inputs={"names": {"default": '["a", "b", "c"]'}})
    assert finished.status == PipelineStatus.SUCCEEDED, finished.error
    assert [r["stdout"] for r in out["each"]["results"]] == ["0-a", "1-b", "2-c"] and out["each"]["count"] == 3


def test_a_failing_item_fails_the_loop_unless_its_node_goes_on(storage):
    finished, _out = _run(storage, [{"id": "each", "type": "loop", "items": "[1, 2]",
                                     "node": {"type": "shell", "command": "exit {{item}}"}}])
    assert finished.status == PipelineStatus.FAILED and "Item 0" in finished.error
    finished, out = _run(storage, [{"id": "each", "type": "loop", "items": "[0, 3]",
                                    "node": {"type": "shell", "command": "exit {{item}}", "continue_on_error": True}}])
    assert finished.status == PipelineStatus.SUCCEEDED
    assert out["each"]["results"][0]["exit_code"] == 0 and "Exit code 3" in out["each"]["results"][1]["error"]


def test_file_writes_appends_reads_and_lists(storage, tmp_path):
    target = tmp_path / "out" / "note.txt"
    finished, out = _run(storage, [
        {"id": "w", "type": "file", "action": "write", "path": str(target), "content": "one\n"},
        {"id": "a", "type": "file", "action": "append", "path": str(target), "content": "two\n", "after": ["w"]},
        {"id": "r", "type": "file", "action": "read", "path": str(target), "after": ["a"]},
        {"id": "l", "type": "file", "action": "list", "path": str(target.parent), "after": ["r"]},
    ])
    assert finished.status == PipelineStatus.SUCCEEDED, finished.error
    assert out["r"]["content"] == "one\ntwo\n" and out["l"]["files"] == ["note.txt"]


def test_forge_comments_on_github_with_the_token(storage, monkeypatch):
    calls = []

    def fake(method, url, headers, data, timeout):
        calls.append((method, url, headers, json.loads(data)))
        return 201, {}, json.dumps({"html_url": "https://github.com/nekdo/proj/issues/7#c1"}).encode()

    monkeypatch.setattr(pipelines, "_http_request", fake)
    finished, out = _run(storage, [{"id": "c", "type": "forge", "repo": "nekdo/proj", "action": "comment",
                                    "number": "7", "body": "Thanks!", "token_secret": "GH"}],
                         secrets={"GH": "ghp_secretvalue123456789012"})
    assert finished.status == PipelineStatus.SUCCEEDED, finished.error
    [(method, url, headers, payload)] = calls
    assert (method, url, payload) == ("POST", "https://api.github.com/repos/nekdo/proj/issues/7/comments",
                                      {"body": "Thanks!"})
    assert headers["Authorization"] == "Bearer ghp_secretvalue123456789012"
    assert out["c"]["url"].endswith("#c1")


def test_forge_opens_a_pull_request_on_forgejo(storage, monkeypatch):
    calls = []

    def fake(method, url, headers, data, timeout):
        calls.append((url, headers.get("Authorization"), json.loads(data)))
        return 201, {}, b'{"number": 3}'

    monkeypatch.setattr(pipelines, "_http_request", fake)
    finished, out = _run(storage, [{"id": "pr", "type": "forge", "platform": "forgejo",
                                    "server": "https://git.example.ts.net/", "repo": "nekdo/proj",
                                    "action": "create_pr", "title": "Fix", "head": "fix", "base": "main",
                                    "token_secret": "FJ"}], secrets={"FJ": "abc"})
    assert finished.status == PipelineStatus.SUCCEEDED, finished.error
    assert calls == [("https://git.example.ts.net/api/v1/repos/nekdo/proj/pulls", "token abc",
                      {"title": "Fix", "body": "", "head": "fix", "base": "main"})]
    assert out["pr"]["json"] == {"number": 3}


def test_forge_says_what_the_server_answered(storage, monkeypatch):
    monkeypatch.setattr(pipelines, "_http_request", lambda *a: (404, {}, b'{"message": "Not Found"}'))
    finished, _out = _run(storage, [{"id": "c", "type": "forge", "repo": "a/b", "action": "close_issue",
                                     "number": "1"}])
    assert finished.status == PipelineStatus.FAILED and "HTTP 404" in finished.error


@pytest.mark.asyncio
async def test_the_editor_builds_a_loop_with_its_node_as_json(storage, tmp_path, monkeypatch):
    from textual.widgets import Input, Select, TextArea

    from ccc.tui.app import CCContinueApp
    from ccc.tui.workflow_edit import WorkflowEditModal

    monkeypatch.setattr("ccc.tui.session_picker.discover_sessions", lambda: [])
    monkeypatch.setattr("ccc.tui.analytics.get_pro_usage", lambda: None)
    pipelines.save(storage, {"name": "flow", "nodes": [{"id": "a", "type": "shell", "command": "true"}]})
    app = CCContinueApp(str(tmp_path / "history.db"))
    async with app.run_test(size=(160, 60)) as pilot:
        await pilot.pause()
        await pilot.press("W")
        await pilot.pause()
        await pilot.press("e")
        await pilot.pause()
        editor = app.screen
        assert isinstance(editor, WorkflowEditModal)
        editor.query_one("#f-type", Select).value = "loop"
        await pilot.pause()
        editor.query_one("#f-items", Input).value = '["x", "y"]'
        editor.query_one("#f-node", TextArea).text = "not json"
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert "not JSON" in str(editor.query_one("#edit-error").render())
        editor.query_one("#f-node", TextArea).text = '{"type": "shell", "command": "echo {{item}}"}'
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert not isinstance(app.screen, WorkflowEditModal), app.screen.query_one("#edit-error").render()
    node = storage.find_pipeline("flow").definition["nodes"][0]
    assert node["type"] == "loop" and node["node"]["command"] == "echo {{item}}"
