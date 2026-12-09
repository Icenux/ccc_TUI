"""The Workflow view (W, #394): the workflows with their graph and runs, running one (with its inputs),
the schedule switch, deleting, the editor (form and JSON), a run's nodes and starting it again from a node,
importing — and the secrets in Settings."""
import json

import pytest
from textual.widgets import Checkbox, DataTable, Input, OptionList, Select, TextArea

from ccc import pipeline_secrets, pipelines
from ccc.models import PipelineStatus
from ccc.storage import Storage
from ccc.tui.app import CCContinueApp
from ccc.tui.layout import ConfirmModal
from ccc.tui.workflow_edit import WorkflowEditModal
from ccc.tui.workflows_page import ImportModal, RunInputsModal, RunModal, WorkflowsScreen, graph, layers


@pytest.fixture(autouse=True)
def _offline(monkeypatch, tmp_path):
    monkeypatch.setattr("ccc.tui.session_picker.discover_sessions", lambda: [])
    monkeypatch.setattr("ccc.tui.analytics.get_pro_usage", lambda: None)
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path / "projects")
    monkeypatch.setenv("CCC_SECRETS_FILE", str(tmp_path / "secrets.json"))


FLOW = {"name": "digest", "title": "Morning digest", "inputs": {"who": {"default": "me"}},
        "triggers": [{"type": "manual"}, {"type": "schedule", "cron": "0 7 * * *"}],
        "nodes": [{"id": "a", "type": "shell", "command": "echo {{input.who}}"},
                  {"id": "b", "type": "shell", "command": "true"},
                  {"id": "c", "type": "merge", "after": ["a", "b"]}]}


def _app(tmp_path, *flows):
    storage = Storage(tmp_path / "history.db")
    for flow in flows:
        pipelines.save(storage, flow)
    return CCContinueApp(str(tmp_path / "history.db")), storage


async def _open(app, pilot):
    await pilot.pause()
    await pilot.press("W")
    await pilot.pause()
    assert isinstance(app.screen, WorkflowsScreen)


def test_layers_put_what_runs_in_parallel_side_by_side():
    assert layers(pipelines.validate(FLOW)) == [["a", "b"], ["c"]]


def test_graph_shows_each_node_with_how_it_went():
    from rich.console import Console

    console = Console(width=100, record=True)
    console.print(graph(pipelines.validate(FLOW), {"a": "done", "b": "error"}))
    text = console.export_text()
    assert "✓ a" in text and "✗ b" in text and "○ c" in text and "← a, b" in text


@pytest.mark.asyncio
async def test_the_view_lists_workflows_and_shows_the_graph(tmp_path):
    app, storage = _app(tmp_path, FLOW)
    async with app.run_test(size=(150, 50)) as pilot:
        await _open(app, pilot)
        table = app.screen.query_one("#workflows-table", DataTable)
        assert table.row_count == 1
        assert "Morning digest" in str(table.get_row_at(0)[0])
        assert app.screen.query_one("#workflows-graph").render()  # drawn


@pytest.mark.asyncio
async def test_run_asks_for_the_inputs_and_queues_a_run(tmp_path):
    app, storage = _app(tmp_path, FLOW)
    async with app.run_test(size=(150, 50)) as pilot:
        await _open(app, pilot)
        await pilot.press("r")
        await pilot.pause()
        assert isinstance(app.screen, RunInputsModal)
        app.screen.query_one("#input-who", Input).value = "you"
        await pilot.press("enter")
        await pilot.pause()
        [run] = storage.list_pipeline_runs("digest")
        assert run.status == PipelineStatus.QUEUED and run.input == {"who": "you"}
        await pilot.press("x")  # stop it
        await pilot.pause()
        assert storage.find_pipeline_run(run.id).status == PipelineStatus.STOPPED


@pytest.mark.asyncio
async def test_space_turns_the_schedule_off_and_on(tmp_path):
    app, storage = _app(tmp_path, FLOW)
    async with app.run_test(size=(150, 50)) as pilot:
        await _open(app, pilot)
        await pilot.press("space")
        await pilot.pause()
        assert not storage.find_pipeline("digest").enabled
        await pilot.press("space")
        await pilot.pause()
        assert storage.find_pipeline("digest").enabled


@pytest.mark.asyncio
async def test_delete_asks_first(tmp_path):
    app, storage = _app(tmp_path, FLOW)
    async with app.run_test(size=(150, 50)) as pilot:
        await _open(app, pilot)
        await pilot.press("delete")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmModal)
        await pilot.press("y")
        await pilot.pause()
        assert storage.find_pipeline("digest") is None


@pytest.mark.asyncio
async def test_the_editor_builds_a_new_workflow(tmp_path):
    app, storage = _app(tmp_path)
    async with app.run_test(size=(160, 60)) as pilot:
        await _open(app, pilot)
        await pilot.press("plus")
        await pilot.pause()
        editor = app.screen
        assert isinstance(editor, WorkflowEditModal)
        editor.query_one("#edit-name", Input).value = "hello"
        editor.query_one("#edit-cron", Input).value = "30 6 * * 1-5"
        editor.query_one("#edit-inputs", TextArea).text = "who=world"
        editor.query_one("#f-command", TextArea).text = "printf %s {{input.who | quote}}"
        editor.query_one("#node-add-type", Select).value = "notify"
        await pilot.pause()
        await pilot.click("#node-add")
        await pilot.pause()
        assert [n["id"] for n in editor.nodes] == ["start", "notify1"]
        editor.query_one("#f-text", TextArea).text = "{{start.stdout}}"
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert not isinstance(app.screen, WorkflowEditModal), app.screen.query_one("#edit-error").render()
    saved = storage.find_pipeline("hello").definition
    assert saved["triggers"] == [{"type": "manual"}, {"type": "schedule", "cron": "30 6 * * 1-5"}]
    assert saved["inputs"]["who"]["default"] == "world"
    assert saved["nodes"][1] == {**saved["nodes"][1], "id": "notify1", "type": "notify", "after": ["start"],
                                 "text": "{{start.stdout}}"}


@pytest.mark.asyncio
async def test_the_editor_says_what_is_wrong_and_saves_nothing(tmp_path):
    app, storage = _app(tmp_path, FLOW)
    async with app.run_test(size=(160, 60)) as pilot:
        await _open(app, pilot)
        await pilot.press("e")
        await pilot.pause()
        editor = app.screen
        editor.query_one("#f-after", Input).value = "nowhere"
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert isinstance(app.screen, WorkflowEditModal)
        assert "isn't a node" in str(editor.query_one("#edit-error").render())
    assert storage.find_pipeline("digest").definition["nodes"][0]["after"] == []


@pytest.mark.asyncio
async def test_the_editor_changes_a_node_type_and_renames_the_workflow(tmp_path):
    app, storage = _app(tmp_path, FLOW)
    async with app.run_test(size=(160, 60)) as pilot:
        await _open(app, pilot)
        await pilot.press("e")
        await pilot.pause()
        editor = app.screen
        editor.query_one("#edit-nodes", OptionList).highlighted = 1  # node b
        await pilot.pause()
        editor.query_one("#f-type", Select).value = "http"
        await pilot.pause()
        editor.query_one("#f-url", Input).value = "https://example.com/{{input.who}}"
        editor.query_one("#f-headers", TextArea).text = "Authorization: Bearer {{secrets.T}}"
        editor.query_one("#f-continue_on_error", Checkbox).value = True
        editor.query_one("#edit-name", Input).value = "digest2"
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert not isinstance(app.screen, WorkflowEditModal), app.screen.query_one("#edit-error").render()
    assert storage.find_pipeline("digest") is None
    node = storage.find_pipeline("digest2").definition["nodes"][1]
    assert (node["type"], node["url"], node["headers"], node["continue_on_error"]) == (
        "http", "https://example.com/{{input.who}}", {"Authorization": "Bearer {{secrets.T}}"}, True)


@pytest.mark.asyncio
async def test_edit_as_json_saves_what_the_editor_gave_back(tmp_path, monkeypatch):
    app, storage = _app(tmp_path, FLOW)
    monkeypatch.setattr("ccc.tui.workflows_page.external_editor.command", lambda storage: ("fake",))
    monkeypatch.setattr("ccc.tui.workflows_page.external_editor.edit",
                        lambda argv, text, folder: text.replace("Morning digest", "Evening digest"))
    monkeypatch.setattr(CCContinueApp, "suspend", lambda self: __import__("contextlib").nullcontext())
    async with app.run_test(size=(150, 50)) as pilot:
        await _open(app, pilot)
        await pilot.press("E")
        await pilot.pause()
    assert storage.find_pipeline("digest").definition["title"] == "Evening digest"


@pytest.mark.asyncio
async def test_a_run_shows_its_nodes_and_starts_again_from_one(tmp_path):
    app, storage = _app(tmp_path, FLOW)
    run = pipelines.start(storage, "digest", here=True)
    await pipelines.execute(storage, run, pipelines.Executors(), {}, poll=0.05)
    async with app.run_test(size=(150, 50)) as pilot:
        await _open(app, pilot)
        await pilot.press("enter")  # to the runs
        await pilot.press("enter")  # the run
        await pilot.pause()
        modal = app.screen
        assert isinstance(modal, RunModal)
        table = modal.query_one("#run-nodes", DataTable)
        assert table.row_count == 3
        table.move_cursor(row=[r.node for r in modal._rows].index("c"))
        await pilot.pause()
        await pilot.press("r")
        await pilot.pause()
        again = storage.list_pipeline_runs("digest")[0]
        assert again.id != run.id and again.resume["from"] == "c" and set(again.resume["outputs"]) == {"a", "b"}


@pytest.mark.asyncio
async def test_import_shows_everything_and_saves_when_confirmed(tmp_path):
    app, storage = _app(tmp_path)
    path = tmp_path / "digest.ccc-workflow.json"
    path.write_text(json.dumps(FLOW))
    async with app.run_test(size=(150, 50)) as pilot:
        await _open(app, pilot)
        await pilot.press("i")
        await pilot.pause()
        assert isinstance(app.screen, ImportModal)
        app.screen.query_one("#import-path", Input).value = str(path)
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmModal)
        assert "echo {{input.who}}" in str(app.screen.query_one("#confirm-text").render())
        await pilot.press("y")
        await pilot.pause()
    assert storage.find_pipeline("digest") is not None


@pytest.mark.asyncio
async def test_secrets_in_settings_show_names_only(tmp_path):
    from ccc.tui.settings import SettingsModal
    from ccc.tui.workflows_page import WorkflowSecretsPanel

    app, storage = _app(tmp_path)
    async with app.run_test(size=(150, 50)) as pilot:
        await pilot.pause()
        app.push_screen(SettingsModal(storage))
        await pilot.pause()
        panel = app.screen.query_one(WorkflowSecretsPanel)
        panel.query_one("#workflow-secret-name", Input).value = "TOKEN"
        panel.query_one("#workflow-secret-value", Input).value = "abc"
        panel.query_one("#workflow-secret-save").press()
        await pilot.pause()
        assert pipeline_secrets.load() == {"TOKEN": "abc"}
        assert "TOKEN" in str(panel.query_one("#workflow-secrets-names").render())
        assert panel.query_one("#workflow-secret-value", Input).value == ""


def _shared_repo(tmp_path, command="npm ci"):
    import subprocess

    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

    repo = tmp_path / "shared"
    repo.mkdir(exist_ok=True)
    if not (repo / ".git").exists():
        git("init", "-q")
        git("config", "user.email", "user@user.abc")
        git("config", "user.name", "User")
    (repo / "bootstrap.json").write_text(json.dumps({
        "name": "bootstrap", "triggers": [{"type": "ccc", "on": "worktree.created"}],
        "nodes": [{"id": "deps", "type": "shell", "command": command}]}))
    git("add", ".")
    git("commit", "-qm", command)
    return repo


@pytest.mark.asyncio
async def test_install_from_git_shows_everything_and_installs_it_off(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    repo = _shared_repo(tmp_path)
    app, storage = _app(tmp_path, FLOW)
    async with app.run_test(size=(150, 50)) as pilot:
        await _open(app, pilot)
        await pilot.press("f")
        await pilot.pause()
        from ccc.tui.workflows_page import InstallModal

        assert isinstance(app.screen, InstallModal)
        app.screen.query_one("#install-url", Input).value = f"file://{repo}"
        await pilot.press("enter")
        for _ in range(50):
            await pilot.pause(0.05)
            if isinstance(app.screen, ConfirmModal):
                break
        assert isinstance(app.screen, ConfirmModal)
        shown = str(app.screen.query_one("#confirm-text").render())
        assert "npm ci" in shown and "off" in shown
        await pilot.press("y")
        await pilot.pause()
        assert storage.find_pipeline("bootstrap").enabled is False
        from io import StringIO

        from rich.console import Console

        console = Console(width=150, file=StringIO())
        console.print(app.screen.query_one("#workflows-graph").content)
        assert "Installed from file://" in console.file.getvalue()
        # F: what changed in the repository, taken only when confirmed
        _shared_repo(tmp_path, "pnpm install")
        await pilot.press("F")
        for _ in range(50):
            await pilot.pause(0.05)
            if isinstance(app.screen, ConfirmModal):
                break
        assert "+" in str(app.screen.query_one("#confirm-text").render())
        await pilot.press("y")
        await pilot.pause()
    assert storage.find_pipeline("bootstrap").definition["nodes"][0]["command"] == "pnpm install"
