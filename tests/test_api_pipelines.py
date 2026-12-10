"""Workflows in the HTTP API (ccc.api_pipelines, #435): what the app shows and may do with them."""
import json

import pytest

from ccc import api, api_scope, pipelines
from ccc.storage import Storage

P = "/api/v1"


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "ccc.db"))


@pytest.fixture
def endpoint(storage):
    api_scope.set_skip_allowed(storage, True)  # starting one from the app needs it (test_run_needs_skip_permissions)
    pipelines.save(storage, pipelines.validate({
        "name": "digest", "title": "Morning digest", "description": "What happened overnight",
        "inputs": {"topic": {"default": "ccc", "description": "what about"}},
        "triggers": [{"type": "manual"}],
        "nodes": [{"id": "ask", "type": "approval", "text": "Go on with {{input.topic}}?"},
                  {"id": "say", "type": "notify", "after": ["ask"], "text": "done"}],
    }))
    return api.Api(storage)


def _error(call) -> api.ApiError:
    with pytest.raises(api.ApiError) as error:
        call()
    return error.value


def test_list_pipelines(storage, endpoint):
    status, listed = endpoint.route("GET", f"{P}/pipelines", {}, {})
    assert status == 200 and len(listed) == 1
    one = listed[0]
    assert (one["name"], one["title"], one["description"]) == ("digest", "Morning digest", "What happened overnight")
    assert one["steps"] == pipelines.describe(storage.find_pipeline("digest").definition)
    assert one["triggers"] == ["manually"] and one["enabled"] is True and one["next_run_at"] is None
    assert one["inputs"] == [{"name": "topic", "default": "ccc", "description": "what about"}]
    assert one["last_run"] is None and one["can_run"] is True
    assert "definition" not in one

    run = pipelines.start(storage, "digest")
    last = endpoint.route("GET", f"{P}/pipelines", {}, {})[1][0]["last_run"]
    assert (last["id"], last["status"], last["status_label"]) == (run.id, "queued", "queued")


def test_runs_of_a_pipeline_newest_first(storage, endpoint):
    ids = [pipelines.start(storage, "digest").id for _ in range(3)]
    status, runs = endpoint.route("GET", f"{P}/pipelines/digest/runs", {"limit": "2"}, {})
    assert status == 200 and [r["id"] for r in runs] == ids[::-1][:2]
    assert len(endpoint.route("GET", f"{P}/pipelines/digest/runs", {}, {})[1]) == 3


def test_run_detail(storage, endpoint):
    run = pipelines.start(storage, "digest")
    storage.add_node_run(run.id, "ask", "approval", 1, status="waiting", input="Go on with ccc?")
    status, shown = endpoint.route("GET", f"{P}/pipeline-runs/{run.id}", {}, {})
    assert status == 200
    assert (shown["pipeline"], shown["title"], shown["trigger"], shown["input"]) == \
        ("digest", "Morning digest", "manual", {"topic": "ccc"})
    assert shown["waiting_node"] == "ask" and shown["finished"] is False
    ask, say = shown["nodes"]
    assert (ask["id"], ask["type"], ask["type_label"], ask["status"], ask["status_label"]) == \
        ("ask", "approval", "approval", "waiting", "waits for you")
    assert ask["input"] == "Go on with ccc?"
    assert (say["id"], say["status"], say["output"], say["error"]) == ("say", "pending", "", "")


def test_a_long_output_is_cut(storage, endpoint):
    run = pipelines.start(storage, "digest")
    record = storage.add_node_run(run.id, "ask", "approval", 1)
    storage.finish_node_run(record, "done", output=json.dumps({"note": "x" * 10_000}))
    ask = endpoint.pipeline_run(run.id)["nodes"][0]
    assert len(ask["output"]) <= 4001 and ask["output"].endswith("…")


def test_the_last_attempt_of_a_node_counts(storage, endpoint):
    run = pipelines.start(storage, "digest")
    first = storage.add_node_run(run.id, "ask", "approval", 1)
    storage.finish_node_run(first, "error", error="boom")
    second = storage.add_node_run(run.id, "ask", "approval", 2)
    storage.finish_node_run(second, "done", output='{"approved": true}')
    ask = endpoint.pipeline_run(run.id)["nodes"][0]
    assert (ask["status"], ask["error"], ask["output"]) == ("done", "", '{"approved": true}')


def test_unknown_pipeline_and_run_are_404(storage, endpoint):
    assert _error(lambda: endpoint.route("GET", f"{P}/pipelines/nope/runs", {}, {})).status == 404
    assert _error(lambda: endpoint.route("GET", f"{P}/pipeline-runs/999", {}, {})).status == 404
    assert _error(lambda: endpoint.route("POST", f"{P}/pipelines/nope/run", {}, {})).status == 404
    assert _error(lambda: endpoint.route("POST", f"{P}/pipeline-runs/999/stop", {}, {})).status == 404
    assert _error(lambda: endpoint.route("POST", f"{P}/pipeline-runs/999/answer", {}, {"approve": True})).status == 404


def test_run_with_inputs(storage, endpoint):
    status, run = endpoint.route("POST", f"{P}/pipelines/digest/run", {}, {"inputs": {"topic": "x"}})
    assert status == 201
    assert (run["status"], run["input"], run["trigger"]) == ("queued", {"topic": "x"}, "manual")
    _status, plain = endpoint.route("POST", f"{P}/pipelines/digest/run", {}, {})
    assert plain["input"] == {"topic": "ccc"}


@pytest.mark.parametrize("body", [{"inputs": {"nope": "1"}}, {"inputs": {"topic": 3}}, {"inputs": []}])
def test_run_rejects_bad_inputs(storage, endpoint, body):
    assert _error(lambda: endpoint.route("POST", f"{P}/pipelines/digest/run", {}, body)).status == 400
    assert storage.list_pipeline_runs() == []


def test_stop(storage, endpoint):
    run = pipelines.start(storage, "digest")
    status, shown = endpoint.route("POST", f"{P}/pipeline-runs/{run.id}/stop", {}, {})
    assert status == 200 and shown["status"] == "stopped" and shown["finished"] is True
    assert _error(lambda: endpoint.route("POST", f"{P}/pipeline-runs/{run.id}/stop", {}, {})).status == 409


def test_answer(storage, endpoint):
    run = pipelines.start(storage, "digest")
    storage.add_node_run(run.id, "ask", "approval", 1, status="waiting")
    assert _error(lambda: endpoint.route("POST", f"{P}/pipeline-runs/{run.id}/answer", {},
                                         {"approve": "yes"})).status == 400
    status, shown = endpoint.route("POST", f"{P}/pipeline-runs/{run.id}/answer", {}, {"approve": True, "note": "ok"})
    assert status == 200 and shown["nodes"][0]["status"] == "approved" and shown["waiting_node"] is None
    # A second phone answering the same step: nothing waits any more.
    assert _error(lambda: endpoint.route("POST", f"{P}/pipeline-runs/{run.id}/answer", {},
                                         {"approve": False})).status == 409


def test_answer_needs_approve(storage, endpoint):
    run = pipelines.start(storage, "digest")
    storage.add_node_run(run.id, "ask", "approval", 1, status="waiting")
    assert _error(lambda: endpoint.answer_pipeline_run(run.id, {})).status == 400


def test_a_workflow_run_is_a_change_for_the_events_stream(storage, endpoint):
    before = endpoint.snapshot()
    assert endpoint.changes(before, endpoint.snapshot()) is None
    run = pipelines.start(storage, "digest")
    after = endpoint.snapshot()
    assert endpoint.changes(before, after) == {"conversations": [], "removed": [], "pipelines": True}
    storage.add_node_run(run.id, "ask", "approval", 1, status="waiting")  # it waits for you now
    assert endpoint.changes(after, endpoint.snapshot()) == {"conversations": [], "removed": [], "pipelines": True}
    later = endpoint.snapshot()
    storage.update_pipeline("digest", enabled=False)
    assert endpoint.changes(later, endpoint.snapshot())["pipelines"] is True


def test_run_needs_skip_permissions(storage, endpoint):
    """A workflow runs commands and Claude without permission checks: the app starts one only when the computer
    allows that (as for a conversation started with "Bypass permissions"); following, approving, stopping stay."""
    api_scope.set_skip_allowed(storage, False)
    assert endpoint.pipelines_list()[0]["can_run"] is False
    assert _error(lambda: endpoint.route("POST", f"{P}/pipelines/digest/run", {}, {})).status == 403
    assert storage.list_pipeline_runs() == []
    run = pipelines.start(storage, "digest")  # started on the computer
    storage.add_node_run(run.id, "ask", "approval", 1, status="waiting")
    assert endpoint.answer_pipeline_run(run.id, {"approve": True})["waiting_node"] is None
    assert endpoint.stop_pipeline_run(run.id)["status"] == "stopped"
