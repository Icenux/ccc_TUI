"""The AI builder (#395, ccc.pipeline_builder): Claude writes or changes a workflow from words — checked, one
more try when it's wrong — and explains a failed run with a fix; `ccc workflow new / change / explain` and the
windows in the Workflow view. Claude is a fake here: what it's asked and what it answers."""
import argparse
import asyncio
import json

import pytest
from textual.widgets import Button, TextArea

from ccc import pipeline_builder, pipelines, pipelines_cli
from ccc.models import PipelineStatus
from ccc.storage import Storage

GOOD = {"name": "hello", "nodes": [{"id": "say", "type": "shell", "command": "echo hi"}]}


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setenv("CCC_SECRETS_FILE", str(tmp_path / "secrets.json"))
    return Storage(tmp_path / "history.db")


def _claude(*answers):
    """A fake Claude answering in turn; .prompts keeps what it was asked."""
    queue = list(answers)

    async def ask(prompt, model):
        ask.prompts.append(prompt)
        answer = queue.pop(0)
        return (True, answer if isinstance(answer, str) else json.dumps(answer)) if answer is not None else (
            False, "rate limited")

    ask.prompts = []
    return ask


def test_a_description_becomes_a_checked_workflow(storage):
    claude = _claude("```json\n" + json.dumps(GOOD) + "\n```")
    proposed = asyncio.run(pipeline_builder.propose("say hi", run_fn=claude))
    assert proposed["nodes"][0]["command"] == "echo hi" and proposed["triggers"] == [{"type": "manual"}]
    assert "say hi" in claude.prompts[0] and '"type": "shell"' not in claude.prompts[0].split("say hi")[1]
    assert "{{secrets.NAME}}" in claude.prompts[0]  # it knows how secrets are used


def test_a_wrong_answer_gets_the_error_and_one_more_try(storage):
    wrong = {"name": "hello", "nodes": [{"id": "say", "type": "shell", "command": "echo hi", "after": ["x"]}]}
    claude = _claude(wrong, GOOD)
    assert asyncio.run(pipeline_builder.propose("say hi", run_fn=claude))["name"] == "hello"
    assert "isn't a node" in claude.prompts[1] and "Correct it." in claude.prompts[1]


def test_two_wrong_answers_say_why(storage):
    with pytest.raises(ValueError, match="isn't valid"):
        asyncio.run(pipeline_builder.propose("say hi", run_fn=_claude("no json", "still none")))
    with pytest.raises(ValueError, match="couldn't answer"):
        asyncio.run(pipeline_builder.propose("say hi", run_fn=_claude(None)))


def test_a_change_shows_the_workflow_and_keeps_its_name(storage):
    claude = _claude({"nodes": [{"id": "say", "type": "shell", "command": "echo hello"}]})
    changed = asyncio.run(pipeline_builder.propose("say hello", pipelines.validate(GOOD), run_fn=claude))
    assert changed["name"] == "hello" and '"command": "echo hi"' in claude.prompts[0]
    diff = pipeline_builder.diff(pipelines.validate(GOOD), changed)
    assert '-      "command": "echo hi"' in diff and '+      "command": "echo hello"' in diff


def _failed_run(storage):
    pipelines.save(storage, {"name": "flow", "nodes": [{"id": "a", "type": "shell", "command": "exit 3"}]})
    run = pipelines.start(storage, "flow", here=True)
    return asyncio.run(pipelines.execute(storage, run, pipelines.Executors(), {}, poll=0.05))


def test_explain_finds_the_failed_node_and_checks_the_fix(storage):
    run = _failed_run(storage)
    fixed = {"name": "flow", "nodes": [{"id": "a", "type": "shell", "command": "exit 0"}]}
    claude = _claude({"explanation": "It exits with 3.", "workflow": fixed})
    explanation, fix = asyncio.run(pipeline_builder.explain(storage, run.id, run_fn=claude))
    assert explanation == "It exits with 3." and fix["nodes"][0]["command"] == "exit 0"
    assert "The node that failed: a" in claude.prompts[0] and "Exit code 3" in claude.prompts[0]
    bad = _claude({"explanation": "Hm.", "workflow": {"nodes": []}})
    explanation, fix = asyncio.run(pipeline_builder.explain(storage, run.id, run_fn=bad))
    assert fix is None and "isn't a valid workflow" in explanation


def _cli(*argv):
    parser = argparse.ArgumentParser()
    pipelines_cli.add_parser(parser.add_subparsers(dest="command"))
    return parser.parse_args(["workflow", *argv])


def test_cli_new_shows_it_and_saves_with_yes(storage, monkeypatch, capsys):
    monkeypatch.setattr(pipeline_builder, "ask_claude", _claude(GOOD, GOOD))
    assert pipelines_cli.run(storage, _cli("new", "say hi")) == 1
    assert "echo hi" in capsys.readouterr().out and storage.find_pipeline("hello") is None
    assert pipelines_cli.run(storage, _cli("new", "say hi", "--yes")) == 0
    assert storage.find_pipeline("hello") is not None


def test_cli_change_and_explain_apply(storage, monkeypatch, capsys):
    run = _failed_run(storage)
    fixed = {"name": "flow", "nodes": [{"id": "a", "type": "shell", "command": "exit 0"}]}
    monkeypatch.setattr(pipeline_builder, "ask_claude", _claude({"explanation": "Exit 3.", "workflow": fixed}))
    assert pipelines_cli.run(storage, _cli("explain", str(run.id), "--apply")) == 0
    assert "Exit 3." in capsys.readouterr().out
    assert storage.find_pipeline("flow").definition["nodes"][0]["command"] == "exit 0"
    monkeypatch.setattr(pipeline_builder, "ask_claude",
                        _claude({"nodes": [{"id": "a", "type": "shell", "command": "true"}]}))
    assert pipelines_cli.run(storage, _cli("change", "flow", "use true", "--yes")) == 0
    assert storage.find_pipeline("flow").definition["nodes"][0]["command"] == "true"


@pytest.mark.asyncio
async def test_the_builder_window_asks_claude_and_saves(tmp_path, monkeypatch):
    from ccc.tui.app import CCContinueApp
    from ccc.tui.workflow_ai import BuilderModal
    from ccc.tui.workflows_page import WorkflowsScreen

    monkeypatch.setattr("ccc.tui.session_picker.discover_sessions", lambda: [])
    monkeypatch.setattr("ccc.tui.analytics.get_pro_usage", lambda: None)
    monkeypatch.setenv("CCC_SECRETS_FILE", str(tmp_path / "secrets.json"))
    monkeypatch.setattr(pipeline_builder, "ask_claude", _claude(GOOD))
    storage = Storage(tmp_path / "history.db")
    app = CCContinueApp(str(tmp_path / "history.db"))
    async with app.run_test(size=(150, 50)) as pilot:
        await pilot.pause()
        await pilot.press("W")
        await pilot.pause()
        assert isinstance(app.screen, WorkflowsScreen)
        await pilot.press("A")
        await pilot.pause()
        modal = app.screen
        assert isinstance(modal, BuilderModal)
        modal.query_one("#ai-description", TextArea).text = "say hi"
        modal.query_one("#ai-ask", Button).press()
        await pilot.pause(0.5)
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert not modal.query_one("#ai-save", Button).disabled
        assert "echo hi" in str(modal.query_one("#ai-preview").render())
        modal.query_one("#ai-save", Button).press()
        await pilot.pause()
        assert isinstance(app.screen, WorkflowsScreen)
    assert storage.find_pipeline("hello") is not None


@pytest.mark.asyncio
async def test_a_failed_run_is_explained_and_fixed_from_its_window(tmp_path, monkeypatch):
    from ccc.tui.app import CCContinueApp
    from ccc.tui.workflow_ai import ExplainModal
    from ccc.tui.workflows_page import RunModal

    monkeypatch.setattr("ccc.tui.session_picker.discover_sessions", lambda: [])
    monkeypatch.setattr("ccc.tui.analytics.get_pro_usage", lambda: None)
    monkeypatch.setenv("CCC_SECRETS_FILE", str(tmp_path / "secrets.json"))
    storage = Storage(tmp_path / "history.db")
    pipelines.save(storage, {"name": "flow", "nodes": [{"id": "a", "type": "shell", "command": "exit 3"}]})
    run = pipelines.start(storage, "flow", here=True)
    await pipelines.execute(storage, run, pipelines.Executors(), {}, poll=0.05)
    assert storage.find_pipeline_run(run.id).status == PipelineStatus.FAILED
    fixed = {"name": "flow", "nodes": [{"id": "a", "type": "shell", "command": "exit 0"}]}
    monkeypatch.setattr(pipeline_builder, "ask_claude", _claude({"explanation": "Exit 3.", "workflow": fixed}))
    app = CCContinueApp(str(tmp_path / "history.db"))
    async with app.run_test(size=(150, 50)) as pilot:
        await pilot.pause()
        app.push_screen(RunModal(storage, run.id))
        await pilot.pause()
        await pilot.press("a")
        await pilot.pause()
        modal = app.screen
        assert isinstance(modal, ExplainModal)
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert "Exit 3." in str(modal.query_one("#ai-preview").render())
        modal.query_one("#ai-apply", Button).press()
        await pilot.pause()
    assert storage.find_pipeline("flow").definition["nodes"][0]["command"] == "exit 0"
