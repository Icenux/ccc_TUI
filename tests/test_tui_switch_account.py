"""The Switch account window (A, #416)."""
from datetime import datetime, timedelta, timezone

import pytest
from textual.widgets import OptionList, Static

from ccc import profiles
from ccc.storage import Storage
from ccc.tui.app import CCContinueApp
from ccc.tui.switch_account import SwitchAccountModal
from ccc.usage_api import ProUsage, WindowUsage


@pytest.fixture(autouse=True)
def _offline(monkeypatch, tmp_path):
    monkeypatch.setattr("ccc.tui.session_picker.discover_sessions", lambda: [])
    monkeypatch.setattr("ccc.tui.analytics.get_pro_usage", lambda: None)
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path / "projects")


@pytest.fixture
def accounts(tmp_path, monkeypatch):
    at = datetime.now(timezone.utc) + timedelta(hours=2)
    usage = {"": ProUsage(WindowUsage(80, at), WindowUsage(40, at), []),
             "team": ProUsage(WindowUsage(10, at), WindowUsage(5, at), [])}
    monkeypatch.setattr("ccc.usage_api.get_pro_usage", lambda force_refresh=False, profile="": usage.get(profile))
    for name in ("team", "off"):
        profiles.add(name, str(tmp_path / f"claude-{name}"))
    profiles.add_command("bot", run="bot {prompt}")
    for folder in (profiles.default_config_dir(), tmp_path / "claude-team", tmp_path / "claude-work"):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".credentials.json").write_text("{}")
    profiles.add("work", str(tmp_path / "claude-work"))


@pytest.mark.asyncio
async def test_lists_the_other_claude_accounts_most_room_first_and_asks_for_the_switch(accounts, tmp_path):
    db = tmp_path / "history.db"
    q = Storage(db).create_queue("web", str(tmp_path), "s1", profile="work")
    app = CCContinueApp(str(db))
    async with app.run_test(size=(140, 50)) as pilot:
        await pilot.pause()
        app.push_screen(SwitchAccountModal(app.storage, q.id))
        await pilot.pause(0.3)
        listing = app.screen.query_one(OptionList)
        shown = [str(listing.get_option_at_index(i).prompt) for i in range(listing.option_count)]
        assert [line.split()[0] for line in shown] == ["team", "(as", "off"]  # bot and work itself left out
        assert "5h 10 %" in shown[0] and "week 5 %" in shown[0]
        assert listing.get_option_at_index(2).disabled  # not signed in
        listing.highlighted = 0
        await pilot.press("enter")
        await pilot.pause()
        assert not isinstance(app.screen, SwitchAccountModal)
    assert Storage(db).get_queue(q.id).switch_to == "team"


@pytest.mark.asyncio
async def test_shows_why_it_cant(accounts, tmp_path):
    db = tmp_path / "history.db"
    storage = Storage(db)
    q = storage.create_queue("web", str(tmp_path), "s1", profile="work")
    storage.set_live_busy(q.id, True)
    app = CCContinueApp(str(db))
    async with app.run_test(size=(140, 50)) as pilot:
        await pilot.pause()
        app.push_screen(SwitchAccountModal(app.storage, q.id))
        await pilot.pause(0.3)
        app.screen.query_one(OptionList).highlighted = 0
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, SwitchAccountModal)
        assert "working right now" in str(app.screen.query_one("#switch-error", Static).render())
