"""Settings → Accounts: Claude accounts added and chosen without a terminal (ccc.tui.accounts)."""
import pytest
from textual.widgets import DataTable, Input, Select, TabbedContent

from ccc import profiles
from ccc.tui.accounts import AccountsPanel
from ccc.tui.app import CCContinueApp
from ccc.tui.settings import SettingsModal


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home with the default ~/.claude and a second, signed-in ~/.claude-chemix."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CCC_PROFILES_FILE", raising=False)
    (home / ".claude").mkdir()
    (home / ".claude-chemix").mkdir()
    (home / ".claude-chemix" / ".credentials.json").write_text("{}")
    (home / ".claude-empty").mkdir()  # nothing of Claude Code in it: not offered
    return home


@pytest.fixture(autouse=True)
def _offline(monkeypatch, tmp_path):
    monkeypatch.setattr("ccc.tui.session_picker.discover_sessions", lambda: [])
    monkeypatch.setattr("ccc.tui.analytics.get_pro_usage", lambda: None)
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path / "projects")


def test_found_folders_are_claude_folders_not_yet_added(home):
    assert profiles.found_folders() == [("chemix", home / ".claude-chemix")]
    profiles.add("chemix", str(home / ".claude-chemix"))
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
        found.value = str(home / ".claude-chemix")
        await pilot.pause()
        assert panel.query_one("#accounts-name", Input).value == "chemix"
        panel._add()
        await pilot.pause()
        added = profiles.get("chemix")
        assert added is not None and added.config_dir == home / ".claude-chemix"
        assert found.disabled  # nothing more to offer
        table = panel.query_one("#accounts-table", DataTable)
        assert table.row_count == 2 and table.cursor_row == 1
        assert "✓" in [str(c) for c in table.get_row_at(1)]
        panel._make_default()
        assert profiles.default_name() == "chemix"
        panel._remove()
        assert profiles.get("chemix") is None and (home / ".claude-chemix").is_dir()

