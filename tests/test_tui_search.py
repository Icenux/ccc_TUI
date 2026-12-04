import json

import pytest
from textual.app import App
from textual.widgets import DataTable, Input

from ccc.storage import Storage
from ccc.tui.conversations import ConversationsScreen
from ccc.tui.search import SearchModal


def _host(screen):
    class Host(App):
        async def on_mount(self):
            await self.push_screen(screen)

    return Host()


@pytest.fixture
def storage(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", root)
    (root / "-p").mkdir(parents=True)
    storage = Storage(tmp_path / "h.db")
    storage.create_queue("alpha", "/p", "sa")
    storage.create_queue("beta", "/p", "sb")
    for sid, text in (("sa", "nothing here"), ("sb", "the [magic] word")):
        (root / "-p" / f"{sid}.jsonl").write_text(json.dumps(
            {"type": "user", "timestamp": "2026-10-13T10:00:00.000Z", "message": {"role": "user", "content": text}}) + "\n")
    return storage


async def _settle(app, pilot, group):
    """Let the window's thread worker (group) finish and its result arrive."""
    import asyncio

    await pilot.pause()
    for _i in range(250):
        if not [w for w in app.workers if w.group == group and not w.is_finished]:
            break
        await asyncio.sleep(0.02)
    await pilot.pause()
    await pilot.pause()


@pytest.mark.asyncio
async def test_slash_searches_and_enter_opens_conversation(storage):
    alpha = storage.list_queues()[0]
    beta = storage.list_queues()[1]
    app = _host(ConversationsScreen(storage, select_queue_id=alpha.id))
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#conversation-queue-list").focus()
        await pilot.press("slash")
        await pilot.pause()
        assert isinstance(app.screen, SearchModal)
        app.screen.query_one("#search-input", Input).value = "MAGIC"
        await pilot.press("enter")
        await _settle(app, pilot, "search")
        table = app.screen.query_one("#search-results", DataTable)
        assert table.row_count == 1
        assert "[magic]" in "".join(str(c) for c in table.get_row_at(0))
        table.focus()
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, ConversationsScreen)
        assert app.screen._current_queue_id == beta.id


@pytest.mark.asyncio
async def test_no_results_message(storage):
    app = _host(SearchModal(storage))
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#search-input", Input).value = "zzz"
        await pilot.press("enter")
        await _settle(app, pilot, "search")
        assert "No matches" in str(app.screen.query_one("#search-status").render())


@pytest.mark.asyncio
async def test_e_exports_current_conversation(storage, tmp_path, monkeypatch):
    storage.set_setting("export_folder", str(tmp_path / "exports"))
    beta = storage.list_queues()[1]
    app = _host(ConversationsScreen(storage, select_queue_id=beta.id))
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#conversation-queue-list").focus()
        await pilot.press("e")
        await pilot.pause()
    files = list((tmp_path / "exports" / "conversations").glob("beta-*.md"))
    assert len(files) == 1 and "the [magic] word" in files[0].read_text()


@pytest.mark.asyncio
async def test_export_is_also_sent_when_settings_say_so(storage, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr("ccc.notify.send_telegram_file", lambda token, chat, path, caption: sent.append((path.name, caption)))
    storage.set_setting("export_folder", str(tmp_path / "exports"))
    storage.set_setting("export_send", "telegram")
    storage.set_setting("telegram_token", "t")
    storage.set_setting("telegram_chat", "c")
    beta = storage.list_queues()[1]
    app = _host(ConversationsScreen(storage, select_queue_id=beta.id))
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#conversation-queue-list").focus()
        await pilot.press("e")
        await app.workers.wait_for_complete()
        await pilot.pause()
    assert len(sent) == 1 and sent[0][0].startswith("beta-") and sent[0][1] == f"ccc: {sent[0][0]}"
    assert len(list((tmp_path / "exports" / "conversations").glob("beta-*.md"))) == 1
