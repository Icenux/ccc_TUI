"""Settings → Accounts: Claude accounts added and chosen without a terminal (ccc.tui.accounts)."""
import pytest
from textual.widgets import DataTable, Input, Select, TabbedContent

from ccc import profiles
from ccc.tui.accounts import AccountsPanel
from ccc.tui.app import CCContinueApp
from ccc.tui.settings import SettingsModal


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home with the default ~/.claude and a second, signed-in ~/.claude-team."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CCC_PROFILES_FILE", raising=False)
    (home / ".claude").mkdir()
    (home / ".claude-team").mkdir()
    (home / ".claude-team" / ".credentials.json").write_text("{}")
    (home / ".claude-empty").mkdir()  # nothing of Claude Code in it: not offered
    return home


@pytest.fixture(autouse=True)
def _offline(monkeypatch, tmp_path):
    monkeypatch.setattr("ccc.tui.session_picker.discover_sessions", lambda: [])
    monkeypatch.setattr("ccc.tui.analytics.get_pro_usage", lambda: None)
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path / "projects")


def test_found_folders_are_claude_folders_not_yet_added(home):
    assert profiles.found_folders() == [("team", home / ".claude-team")]
    profiles.add("team", str(home / ".claude-team"))
    assert profiles.found_folders() == []


def test_suggested_name():
    from pathlib import Path
    assert profiles.suggested_name(Path("/h/.claude-Work Acc")) == "work-acc"
    assert profiles.suggested_name(Path("/h/.claude_x")) == "x"
    assert profiles.suggested_name(Path("/h/.claude-")) == ""


@pytest.mark.asyncio
async def test_add_a_found_account_and_make_it_the_default(home, tmp_path):
    app = CCContinueApp(str(tmp_path / "history.db"))
    async with app.run_test(size=(140, 50)) as pilot:
        await pilot.pause()
        await pilot.press("ctrl+p")
        await pilot.pause()
        assert isinstance(app.screen, SettingsModal)
        app.screen.query_one("#settings-tabs", TabbedContent).active = "settings-tab-accounts"
        await pilot.pause()
        panel = app.screen.query_one(AccountsPanel)
        found = panel.query_one("#accounts-found", Select)
        found.value = str(home / ".claude-team")
        await pilot.pause()
        assert panel.query_one("#accounts-name", Input).value == "team"
        panel._add()
        await pilot.pause()
        added = profiles.get("team")
        assert added is not None and added.config_dir == home / ".claude-team"
        assert found.disabled  # nothing more to offer
        table = panel.query_one("#accounts-table", DataTable)
        assert table.row_count == 2 and table.cursor_row == 1
        assert "✓" in [str(c) for c in table.get_row_at(1)]
        panel._make_default()
        assert profiles.default_name() == "team"
        panel._remove()  # asks first
        await pilot.pause()
        assert profiles.get("team") is not None
        await pilot.press("y")
        await pilot.pause()
        assert profiles.get("team") is None and (home / ".claude-team").is_dir()



def test_account_colours_are_stored_and_kept(home):
    profiles.add("team", str(home / ".claude-team"))
    profiles.set_color("team", "blue")
    profiles.set_color("", "orange")  # the account ccc was started with
    profiles.add("other", str(home / ".claude-other"))  # rewriting the file keeps both
    profiles.set_default("team")
    assert profiles.color("team") == "blue" and profiles.color("") == "orange"
    assert profiles.color_hex("team") == "#5f87ff" and profiles.color_hex(None) == "#ff8700"
    assert profiles.color_hex("other") == "" and profiles.color_hex("gone") == ""
    profiles.set_color("team", "")
    assert profiles.color_hex("team") == ""
    with pytest.raises(profiles.ProfileError):
        profiles.set_color("team", "beige")
    with pytest.raises(profiles.ProfileError):
        profiles.set_color("gone", "red")


def test_conversation_name_has_its_accounts_colour(home):
    from ccc.models import Queue
    from ccc.tui.layout import queue_label

    profiles.add("team", str(home / ".claude-team"))
    profiles.set_color("team", "purple")
    queue = Queue(id=1, name="Kompas", project_path="/p", session_id="s1", profile="team")
    name = queue_label(queue, unseen=True)
    span = [s for s in name.spans if name.plain[s.start:s.end] == "Kompas"][0]
    assert "#af5fff" in str(span.style) and "bold" in str(span.style)
    plain = queue_label(Queue(id=2, name="Jiná", project_path="/p", session_id="s2"), unseen=False)
    assert all("#" not in str(s.style) for s in plain.spans if plain.plain[s.start:s.end] == "Jiná")


@pytest.mark.asyncio
async def test_colour_is_chosen_for_the_selected_account(home, tmp_path):
    profiles.add("team", str(home / ".claude-team"))
    app = CCContinueApp(str(tmp_path / "history.db"))
    async with app.run_test(size=(140, 50)) as pilot:
        await pilot.pause()
        await pilot.press("ctrl+p")
        await pilot.pause()
        app.screen.query_one("#settings-tabs", TabbedContent).active = "settings-tab-accounts"
        await pilot.pause()
        panel = app.screen.query_one(AccountsPanel)
        table = panel.query_one("#accounts-table", DataTable)
        color = panel.query_one("#accounts-color", Select)
        table.move_cursor(row=1)
        await pilot.pause()
        color.value = "green"
        await pilot.pause()
        assert profiles.color("team") == "green" and profiles.color("") == ""
        table.move_cursor(row=0)
        await pilot.pause()
        assert color.value == Select.NULL and profiles.color("team") == "green"
        table.move_cursor(row=1)
        await pilot.pause()
        assert color.value == "green"


async def _accounts_panel(pilot, app):
    await pilot.pause()
    await pilot.press("ctrl+p")
    await pilot.pause()
    app.screen.query_one("#settings-tabs", TabbedContent).active = "settings-tab-accounts"
    await pilot.pause()
    return app.screen.query_one(AccountsPanel)


@pytest.mark.asyncio
async def test_sign_in_runs_claude_auth_login_for_the_account(home, tmp_path, monkeypatch):
    import contextlib
    import subprocess

    profiles.add("work", str(home / ".claude-work"))
    calls = []

    def fake_run(argv, env=None):
        calls.append((argv, env["CLAUDE_CONFIG_DIR"]))
        (home / ".claude-work" / ".credentials.json").write_text("{}")
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr("ccc.tui.accounts.subprocess.run", fake_run)
    app = CCContinueApp(str(tmp_path / "history.db"))
    monkeypatch.setattr(app, "suspend", contextlib.nullcontext)
    async with app.run_test(size=(140, 50)) as pilot:
        panel = await _accounts_panel(pilot, app)
        table = panel.query_one("#accounts-table", DataTable)
        table.move_cursor(row=1)
        await pilot.pause()
        assert "✗" in str(table.get_row_at(1)[3])
        panel._login()
        await pilot.pause()
        assert calls == [(["claude", "auth", "login"], str(home / ".claude-work"))]
        assert str(table.get_row_at(1)[3]) == "✓"
        assert "signed in" in str(panel.query_one("#accounts-info").render())


@pytest.mark.asyncio
async def test_status_line_is_connected_and_disconnected_per_account(home, tmp_path):
    import json

    from textual.widgets import Button

    (home / ".claude" / "settings.json").write_text(json.dumps({"statusLine": {"type": "command", "command": "mine.sh"}}))
    app = CCContinueApp(str(tmp_path / "history.db"))
    async with app.run_test(size=(140, 50)) as pilot:
        panel = await _accounts_panel(pilot, app)
        table = panel.query_one("#accounts-table", DataTable)
        button = panel.query_one("#accounts-statusline", Button)
        assert str(table.get_row_at(0)[4]) == "—" and "Connect" in str(button.label)
        panel._toggle_statusline()
        await pilot.pause()
        command = json.loads((home / ".claude" / "settings.json").read_text())["statusLine"]["command"]
        assert command.endswith("statusline --then mine.sh")
        assert str(table.get_row_at(0)[4]) == "✓" and "Disconnect" in str(button.label)
        panel._toggle_statusline()
        await pilot.pause()
        assert json.loads((home / ".claude" / "settings.json").read_text())["statusLine"]["command"] == "mine.sh"


@pytest.mark.asyncio
async def test_add_an_agent_api_from_settings(home, tmp_path, monkeypatch):
    from textual.widgets import Button, TextArea

    from ccc.tui.accounts import AgentApiModal

    monkeypatch.setenv("CCC_PROFILES_FILE", str(tmp_path / "profiles.json"))
    app = CCContinueApp(str(tmp_path / "history.db"))
    async with app.run_test(size=(140, 50)) as pilot:
        panel = await _accounts_panel(pilot, app)
        panel.query_one("#accounts-add-api", Button).press()
        await pilot.pause()
        modal = app.screen
        assert isinstance(modal, AgentApiModal)
        modal.query_one("#api-name", Input).value = "local"
        modal.query_one("#api-run", Input).value = "agent -p {prompt}"
        modal.query_one("#api-env", TextArea).text = "OPENAI_API_KEY={key}\nnot-a-pair"
        modal.query_one("#api-key", Input).value = "sk-123"
        modal.action_save()
        await pilot.pause()
        assert app.screen is modal and "NAME=VALUE" in str(modal.query_one("#api-error").render())
        modal.query_one("#api-env", TextArea).text = "OPENAI_API_KEY={key}"
        modal.action_save()
        await pilot.pause()
        assert app.screen is not modal
        agent = profiles.get("local")
        assert agent.is_command and agent.run == "agent -p {prompt}" and agent.key == "sk-123"
        assert profiles.command_env(agent) == {"OPENAI_API_KEY": "sk-123"}
        table = panel.query_one("#accounts-table", DataTable)
        assert table.get_row_at(table.cursor_row)[0].plain == "local"
        assert panel.query_one("#accounts-login", Button).disabled


@pytest.mark.asyncio
async def test_forgetting_an_agent_api_asks_first_it_cant_be_undone(home, tmp_path, monkeypatch):
    from textual.widgets import Button

    from ccc.tui.layout import ConfirmModal

    monkeypatch.setenv("CCC_PROFILES_FILE", str(tmp_path / "profiles.json"))
    profiles.add_command("local", run="agent -p {prompt}", key="sk-123")
    app = CCContinueApp(str(tmp_path / "history.db"))
    async with app.run_test(size=(140, 50)) as pilot:
        panel = await _accounts_panel(pilot, app)
        table = panel.query_one("#accounts-table", DataTable)
        table.move_cursor(row=1)
        await pilot.pause()
        panel.query_one("#accounts-remove", Button).press()
        await pilot.pause()
        assert isinstance(app.screen, ConfirmModal)
        await pilot.press("n")
        await pilot.pause()
        assert profiles.get("local") is not None and profiles.get("local").key == "sk-123"
        panel.query_one("#accounts-remove", Button).press()
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        assert profiles.get("local") is None
