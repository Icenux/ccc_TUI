"""The Board view and the Edit board window (#264) — without tmux (board_tmux
is tested against a real tmux in test_board_tmux.py)."""
import pytest
from textual.app import App
from textual.widgets import DataTable, OptionList

from ccc.models import DeliveryMode
from ccc.storage import Storage
from ccc.tui.board_edit import EditBoardModal, warning_text
from ccc.tui.conversations import ConversationsScreen


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path / "projects")
    storage = Storage(tmp_path / "x.db")
    for name in ("shop-api", "docs-site", "infra"):
        storage.create_queue(name, str(tmp_path / name), f"s-{name}", delivery_mode=DeliveryMode.INTERACTIVE)
    storage.create_queue("headless", str(tmp_path / "h"), "s-h")
    return storage


class Host(App):
    def __init__(self, screen):
        super().__init__()
        self._first = screen
        self.result = "unset"

    async def on_mount(self):
        def done(result):
            self.result = result

        await self.push_screen(self._first, done if isinstance(self._first, EditBoardModal) else None)


async def test_new_board_takes_the_ticked_conversations_in_order(storage):
    app = Host(EditBoardModal(storage, None, (200, 60)))
    async with app.run_test(size=(140, 50)) as pilot:
        await pilot.press(*"shop", "enter")  # the name; Enter goes on to the list
        tiles = app.screen.query_one("#board-tiles", OptionList)
        assert tiles.has_focus
        ids = [tiles.get_option_at_index(i).id for i in range(tiles.option_count)]
        # Only interactive conversations: the headless one has no Claude Code to show.
        assert "q4" not in ids
        tiles.highlighted = ids.index("q2")
        await pilot.press("enter")
        tiles.highlighted = ids.index("q1")
        await pilot.press("enter")
        tiles.highlighted = ids.index("sh0")  # a shell in the home folder
        await pilot.press("enter")
        assert "1" in tiles.get_option("q2").prompt.plain and "2" in tiles.get_option("q1").prompt.plain
        await pilot.press("ctrl+s")
    board = storage.find_board(app.result)
    assert board.name == "shop"
    tiles = storage.board_tiles(board.id)
    assert [(t.position, t.queue_id) for t in tiles][:2] == [(1, 2), (2, 1)]
    assert tiles[2].is_shell and tiles[2].folder
    assert storage.boarded_queues() == {2: board.id, 1: board.id}


async def test_unticking_puts_the_conversation_back(storage):
    board = storage.create_board("shop", 2)
    storage.set_board_tiles(board.id, [(None, 1, None), (None, 2, None)])
    app = Host(EditBoardModal(storage, board.id, (200, 60)))
    async with app.run_test(size=(140, 50)) as pilot:
        tiles = app.screen.query_one("#board-tiles", OptionList)
        ids = [tiles.get_option_at_index(i).id for i in range(tiles.option_count)]
        tiles.focus()
        tiles.highlighted = ids.index("q1")
        await pilot.press("enter")
        await pilot.press("ctrl+s")
    assert storage.boarded_queues() == {2: board.id}
    assert storage.board_tiles(board.id)[0].position == 1


async def test_a_conversation_on_another_board_is_not_offered(storage):
    other = storage.create_board("other", 2)
    storage.set_board_tiles(other.id, [(None, 3, None)])
    app = Host(EditBoardModal(storage, None, (200, 60)))
    async with app.run_test(size=(140, 50)):
        tiles = app.screen.query_one("#board-tiles", OptionList)
        ids = {tiles.get_option_at_index(i).id for i in range(tiles.option_count)}
        assert "q3" not in ids and {"q1", "q2"} <= ids


async def test_a_board_needs_a_name(storage):
    app = Host(EditBoardModal(storage, None, (200, 60)))
    async with app.run_test(size=(140, 50)) as pilot:
        await pilot.press("ctrl+s")
        assert isinstance(app.screen, EditBoardModal)
    assert storage.list_boards() == []


def test_small_tiles_are_warned_about():
    assert warning_text(5, 3, (160, 45)) != ""  # big + 2 on a laptop: the right ones are 63 × 17
    assert warning_text(1, 1, (200, 60)) == ""
    assert warning_text(2, 0, (200, 60)) == ""


async def test_conversations_on_a_board_are_not_listed(storage):
    board = storage.create_board("shop", 2)
    storage.set_board_tiles(board.id, [(None, 1, None)])

    class ConversationsHost(App):
        async def on_mount(self):
            await self.push_screen(ConversationsScreen(storage))

    app = ConversationsHost()
    async with app.run_test(size=(140, 50)) as pilot:
        await pilot.pause()
        listed = app.screen._listed_ids
        assert 1 not in listed and {2, 3, 4} <= set(listed)
        table = app.screen.query_one("#conversation-queue-list", DataTable)
        assert all("shop-api" not in str(table.get_row_at(i)[0]) for i in range(table.row_count))
