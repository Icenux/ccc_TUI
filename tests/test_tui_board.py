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


class FakeTmux:
    """ccc.board_tmux for the Board view: one board shown, nothing really run."""

    def __init__(self, board_id):
        self.board_id = board_id
        self.removed = []

    def available(self):
        return True

    def show(self, *args):
        return True

    def shown_board(self):
        return self.board_id

    def board_windows(self):
        return {self.board_id: "@1"}

    def remove_tile(self, storage, tile_id):
        self.removed.append(tile_id)
        storage.remove_board_tile(tile_id)

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


async def test_delete_on_a_shell_tile_asks_first_a_conversation_just_goes_back(storage, tmp_path, monkeypatch):
    # Del on a shell ends the shell and what runs in it: not without a question.
    from ccc.tui.board import BoardScreen
    from ccc.tui.layout import ConfirmModal

    board = storage.create_board("shop", 1)
    conversation, shell = storage.set_board_tiles(board.id, [(None, 1, None), (None, None, str(tmp_path))])
    fake = FakeTmux(board.id)
    monkeypatch.setattr("ccc.tui.board.board_tmux", fake)
    monkeypatch.setattr("ccc.tui.board.managed_sessions.shell_pids", lambda: {})
    app = Host(BoardScreen(storage, board.id))
    async with app.run_test(size=(160, 50)) as pilot:
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        screen = app.screen
        tiles = screen.query_one("#board-tiles", DataTable)
        tiles.focus()
        tiles.move_cursor(row=screen._tile_rows.index(shell.id))
        await pilot.press("delete")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmModal)
        await pilot.press("n")
        await pilot.pause()
        assert fake.removed == [] and storage.find_board_tile(shell.id) is not None

        await pilot.press("delete")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert fake.removed == [shell.id]

        tiles.move_cursor(row=screen._tile_rows.index(conversation.id))
        await pilot.press("delete")
        await pilot.pause()
        await app.workers.wait_for_complete()
        assert app.screen is screen  # no question: the conversation goes on in Conversations
        assert fake.removed == [shell.id, conversation.id]


def test_title_of_a_plain_shell_tile():
    from ccc.tui.board import tile_title

    assert tile_title(3, None, False, False, "/srv/proj") == "3 $ CLI · /srv/proj"


def test_title_of_an_agent_in_a_shell_tile():
    # #410: the agent, its state and the marker in its colour (a tmux style).
    from ccc.tile_agents import BLOCKED, DONE, IDLE, AgentState
    from ccc.tui.board import tile_title

    blocked = tile_title(2, None, False, False, "/srv/a#b", AgentState("claude", BLOCKED, "test"))
    assert blocked == "2 #[bold,fg=colour33]●#[default] claude · needs you · /srv/a##b"
    done = tile_title(2, None, False, False, "/srv", AgentState("claude", DONE, "test"))
    assert "#[bold,fg=#00af00]●#[default] claude · done" in done
    assert tile_title(2, None, False, False, "/srv", AgentState("claude", IDLE, "test")) == \
        "2 #[dim]○#[default] claude · /srv"


def test_a_conversation_title_keeps_its_name_out_of_tmux_styles(storage, tmp_path):
    from ccc.tui.board import tile_title

    queue = storage.create_queue("#[fg=red]x", str(tmp_path / "p"), "s-x", delivery_mode=DeliveryMode.INTERACTIVE)
    assert "##[fg=red]x" in tile_title(1, queue, False, False)
