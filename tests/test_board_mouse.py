"""The mouse on a board (#414): border dragging kept in the shape, Alt+drag swaps, the tile menu."""
import shutil

import pytest

from ccc import board_cli, board_layout, board_tmux
from ccc.board_layout import Cell, insert_tile, leaf, split
from tests.test_board_tmux import geometry, make_board, server, storage, tmux  # noqa: F401 — fixtures


def test_a_new_tile_beside_or_under_one_shares_its_room():
    assert insert_tile(None, 1, 9, "h") == leaf(9)
    assert insert_tile(leaf(1), 1, 9, "h") == split("h", [leaf(1), leaf(9)])
    row = split("h", [leaf(1, 2.0), leaf(2, 1.0)])
    assert insert_tile(row, 1, 9, "h") == split("h", [leaf(1, 1.0), leaf(9, 1.0), leaf(2, 1.0)])
    assert insert_tile(row, 2, 9, "v") == split("h", [leaf(1, 2.0), split("v", [leaf(2), leaf(9)], 1.0)])
    nested = split("v", [row, leaf(3)])
    assert board_layout.shape_tiles(insert_tile(nested, 3, 9, "h")) == [1, 2, 3, 9]
    assert board_layout.shape_tiles(insert_tile(row, 7, 9, "v")) == [1, 2, 9]  # not on it: at the end


def test_dragged_sizes_become_the_weights():
    cell = Cell("h", 160, 40, children=[Cell("p", 100, 40, pane=5), Cell("p", 59, 40, x=101, pane=6)])
    shape = board_layout.shape_of(cell, {5: 1, 6: 2})
    assert [c["s"] for c in shape["c"]] == [100, 59]
    laid = board_layout.fit(shape, 320, 40, {1: 5, 2: 6})
    assert abs(laid.children[0].width / laid.children[1].width - 100 / 59) < 0.05  # wider window, same split


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_a_dragged_border_survives_a_resized_window(server, storage):
    board = make_board(storage, preset=board_layout.TWO, queues=(1, 2))
    board_tmux.show(storage, board.id, storage.db_path)
    window = board_tmux.board_windows()[board.id]
    first, second = (t.id for t in storage.board_tiles(board.id))
    panes = board_tmux.tile_panes(window)
    board_tmux._tmux("resize-pane", "-t", panes[first], "-x", "90")  # what dragging the border does
    assert board_cli.run(["--db", storage.db_path, "capture"]) == 0  # MouseDragEnd1Border
    assert storage.find_board(board.id).shape is not None
    before = geometry(window)
    ratio = before[panes[first]][2] / before[panes[second]][2]
    board_tmux._tmux("resize-window", "-t", window, "-x", "220")
    board_tmux.relayout(storage, board.id)
    after = geometry(window)
    assert after[panes[first]][2] > before[panes[first]][2]
    assert abs(after[panes[first]][2] / after[panes[second]][2] - ratio) < 0.1


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_alt_drag_swaps_two_tiles_and_nothing_else(server, storage):
    main, _strip = server
    board = make_board(storage, preset=board_layout.BIG)
    board_tmux.show(storage, board.id, storage.db_path)
    window = board_tmux.board_windows()[board.id]
    first, second, third = (t.id for t in storage.board_tiles(board.id))
    panes = board_tmux.tile_panes(window)
    assert board_cli.run(["--db", storage.db_path, "drag-swap", panes[first], panes[third]]) == 0
    assert [t.id for t in storage.board_tiles(board.id)] == [third, second, first]
    assert not board_tmux.swap_panes(window, panes[first], main)  # never with ccc
    assert not board_tmux.swap_panes(window, panes[first], panes[first])
    assert board_cli.run(["--db", storage.db_path, "drag-swap", "", panes[first]]) == 0  # began outside a tile
    assert [t.id for t in storage.board_tiles(board.id)] == [third, second, first]


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_the_tile_menu_splits_closes_and_lays_out(server, storage, tmp_path):
    board = make_board(storage, preset=board_layout.TWO, queues=(1, 2))
    board_tmux.show(storage, board.id, storage.db_path)
    window = board_tmux.board_windows()[board.id]
    first, second = (t.id for t in storage.board_tiles(board.id))
    db = ["--db", storage.db_path]
    assert board_cli.run([*db, "tile-menu", "split-v", "--pane", board_tmux.tile_panes(window)[first]]) == 0
    tiles = storage.board_tiles(board.id)
    new = next(t for t in tiles if t.id not in (first, second))
    assert new.is_shell and new.folder == str(tmp_path / "p1")  # the conversation's project
    assert [t.id for t in tiles] == [first, new.id, second]
    panes = board_tmux.tile_panes(window)
    sizes = geometry(window)
    assert sizes[panes[new.id]][1] > sizes[panes[first]][1]  # under it
    assert sizes[panes[new.id]][0] == sizes[panes[first]][0]
    assert board_tmux.active_tile(window) == new.id  # the keyboard in the new shell
    assert board_cli.run([*db, "tile-menu", "layout", "1", "--pane", panes[first]]) == 0
    assert storage.find_board(board.id).preset == board_layout.ONE and storage.find_board(board.id).shape is None
    assert board_cli.run([*db, "tile-menu", "close", "--pane", panes[new.id]]) == 0
    assert [t.id for t in storage.board_tiles(board.id)] == [first, second]
    assert board_cli.run([*db, "tile-menu", "layout", "9", "--pane", panes[first]]) == 1


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_a_full_board_says_so(server, storage, monkeypatch):
    board = make_board(storage, queues=(1,))
    board_tmux.show(storage, board.id, storage.db_path)
    tile = storage.board_tiles(board.id)[0]
    monkeypatch.setattr(board_layout, "MAX_TILES", 1)
    told = []
    monkeypatch.setattr(board_tmux, "tell", lambda client, message: told.append(message))
    pane = board_tmux.tile_panes(board_tmux.board_windows()[board.id])[tile.id]
    assert board_cli.run(["--db", storage.db_path, "tile-menu", "split-h", "--pane", pane]) == 1
    assert told and "full" in told[0]


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_the_mouse_is_bound_only_while_a_board_is_shown(server, storage):
    board = make_board(storage)
    board_tmux.show(storage, board.id, storage.db_path)
    keys = tmux("list-keys", "-T", "root")
    for key in ("MouseDrag1Border", "MouseDragEnd1Border", "M-MouseDragEnd1Pane", "MouseUp3Border"):
        assert key in keys
    assert "display-menu" in keys and "resize-pane -M" in keys
    board_tmux.hide(storage)
    bound = {line.split()[3] for line in tmux("list-keys", "-T", "root").splitlines() if len(line.split()) > 3}
    assert not bound & {"MouseUp3Border", "M-MouseDragEnd1Pane", "MouseDragEnd1Border"}


def test_the_tile_menu_has_every_item():
    menu = board_tmux.tile_menu()
    assert menu[:2] == ("display-menu", "-O")
    text = " ".join(menu)
    for needed in ("split-h", "split-v", "resize-pane -Z", "layout-mode on", "resume --pane", "confirm-before",
                   *(f"layout {p} " for p in board_layout.PRESETS)):
        assert needed in text
