"""Boards in the database (#264): a conversation is on one board at most."""
import pytest

from ccc.models import DeliveryMode
from ccc.storage import Storage


@pytest.fixture
def storage(tmp_path):
    storage = Storage(tmp_path / "x.db")
    for n in range(1, 5):
        storage.create_queue(f"q{n}", str(tmp_path / f"p{n}"), f"s{n}", delivery_mode=DeliveryMode.INTERACTIVE)
    return storage


def test_create_list_update_delete(storage):
    shop = storage.create_board("shop", 5)
    night = storage.create_board("night", 2)
    assert [b.name for b in storage.list_boards()] == ["shop", "night"]
    storage.update_board(shop.id, name="shop!", preset=3, shape='{"tile":1}', is_open=True)
    board = storage.find_board(shop.id)
    assert (board.name, board.preset, board.shape, board.is_open) == ("shop!", 3, '{"tile":1}', True)
    with pytest.raises(ValueError):
        storage.update_board(shop.id, position=3)
    storage.set_board_tiles(night.id, [(None, 1, None), (None, None, "/tmp")])
    tiles = storage.delete_board(night.id)
    assert len(tiles) == 2 and storage.find_board(night.id) is None
    assert storage.boarded_queues() == {}


def test_tiles_keep_their_ids_and_take_the_given_order(storage):
    board = storage.create_board("shop", 2)
    first = storage.set_board_tiles(board.id, [(None, 1, None), (None, None, "~/x"), (None, 2, None)])
    assert [(t.position, t.queue_id, t.folder) for t in first] == [(1, 1, None), (2, None, "~/x"), (3, 2, None)]
    ids = {t.queue_id or t.folder: t.id for t in first}
    again = storage.set_board_tiles(board.id, [(ids[2], 2, None), (ids[1], 1, None)])
    assert [(t.id, t.position) for t in again] == [(ids[2], 1), (ids[1], 2)]
    assert first[1].is_shell and not first[0].is_shell


def test_a_conversation_moves_from_one_board_to_another(storage):
    shop = storage.create_board("shop", 2)
    night = storage.create_board("night", 2)
    storage.set_board_tiles(shop.id, [(None, 1, None), (None, 2, None)])
    storage.set_board_tiles(night.id, [(None, 1, None)])
    assert storage.boarded_queues() == {1: night.id, 2: shop.id}
    assert [t.queue_id for t in storage.board_tiles(shop.id)] == [2]


def test_taking_a_tile_off_numbers_the_rest_again(storage):
    board = storage.create_board("shop", 2)
    tiles = storage.set_board_tiles(board.id, [(None, 1, None), (None, 2, None), (None, 3, None)])
    storage.remove_board_tile(tiles[0].id)
    assert [(t.queue_id, t.position) for t in storage.board_tiles(board.id)] == [(2, 1), (3, 2)]
    assert storage.remove_board_tile(9999) is None


def test_archiving_or_deleting_a_conversation_takes_it_off_its_board(storage):
    board = storage.create_board("shop", 2)
    storage.set_board_tiles(board.id, [(None, 1, None), (None, 2, None), (None, 3, None)])
    storage.set_queue_archived(1, True)
    storage.delete_queue(2)
    assert [(t.queue_id, t.position) for t in storage.board_tiles(board.id)] == [(3, 1)]
    storage.set_queue_archived(1, False)  # restored: back in Conversations, not on the board
    assert storage.boarded_queues() == {3: board.id}


def test_reordering(storage):
    board = storage.create_board("shop", 2)
    tiles = storage.set_board_tiles(board.id, [(None, 1, None), (None, 2, None)])
    storage.order_board_tiles(board.id, [tiles[1].id, tiles[0].id])
    assert [t.queue_id for t in storage.board_tiles(board.id)] == [2, 1]
