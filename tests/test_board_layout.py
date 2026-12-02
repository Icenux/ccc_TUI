"""Where a board's tiles sit (#264, ccc.board_layout) — pure geometry."""
import json

import pytest

from ccc import board_layout as L


def leaves(shape):
    return L.shape_tiles(shape)


@pytest.mark.parametrize("preset", L.PRESETS)
@pytest.mark.parametrize("count", range(1, L.MAX_TILES + 1))
def test_every_preset_places_every_tile_once(preset, count):
    tiles = list(range(10, 10 + count))
    shape = L.preset_shape(preset, tiles)
    assert sorted(leaves(shape)) == tiles


def test_the_presets_shapes():
    assert L.preset_shape(L.ONE, [1]) == L.leaf(1)
    assert L.preset_shape(L.ONE, [1, 2])["t"] == "v"
    two = L.preset_shape(L.TWO, [1, 2])
    assert two["t"] == "h" and leaves(two) == [1, 2]
    three = L.preset_shape(L.THREE, [1, 2, 3])
    assert three["t"] == "h" and len(three["c"]) == 3
    grid = L.preset_shape(L.GRID, [1, 2, 3, 4])
    assert grid["t"] == "v" and [leaves(row) for row in grid["c"]] == [[1, 2], [3, 4]]
    big = L.preset_shape(L.BIG, [1, 2, 3])
    assert big["t"] == "h" and big["c"][0] == L.leaf(1) and big["c"][1]["t"] == "v"
    assert L.preset_shape(L.TWO, []) is None


def _check(cell):
    """Children fill their split exactly, one cell of border between them."""
    if cell.kind == "p":
        return
    if cell.kind == "h":
        assert sum(c.width for c in cell.children) + len(cell.children) - 1 == cell.width
        assert all(c.height == cell.height and c.y == cell.y for c in cell.children)
    else:
        assert sum(c.height for c in cell.children) + len(cell.children) - 1 == cell.height
        assert all(c.width == cell.width and c.x == cell.x for c in cell.children)
    for child in cell.children:
        _check(child)


@pytest.mark.parametrize("preset", L.PRESETS)
def test_the_window_layout_adds_up(preset):
    shape = L.preset_shape(preset, [1, 2, 3, 4, 5])
    cell = L.window(160, 45, shape, {t: t + 10 for t in range(1, 6)}, tabs=1, bar=2, ccc=3, strip=4)
    assert (cell.width, cell.height) == (160, 45)
    _check(cell)
    ccc = cell.find(3)
    assert (ccc.width, ccc.height) == (L.SIDEBAR_COLUMNS, 43)
    assert cell.find(1).height == L.TABS_ROWS and cell.find(2).height == L.BAR_ROWS
    assert cell.find(4).height == L.STRIP_ROWS and cell.find(4).width == 160
    assert sorted(cell.panes()) == [1, 2, 3, 4, 11, 12, 13, 14, 15]


def test_a_taller_key_strip_takes_its_rows_from_the_tiles():
    cell = L.window(100, 40, L.leaf(1), {1: 9}, tabs=1, bar=2, ccc=3, strip=4, strip_rows=3)
    _check(cell)
    assert cell.find(4).height == 3 and cell.find(1).height == L.TABS_ROWS


def test_without_ccc_the_board_has_the_whole_width():
    cell = L.window(120, 40, L.preset_shape(L.TWO, [1, 2]), {1: 11, 2: 12}, tabs=1, bar=2)
    _check(cell)
    assert cell.find(11).x == 0 and cell.find(12).x + cell.find(12).width == 120


def test_a_board_without_tiles_is_just_its_tabs_and_bar():
    cell = L.window(120, 40, None, {}, tabs=1, bar=2, ccc=3, strip=4)
    _check(cell)
    assert sorted(cell.panes()) == [1, 2, 3, 4]


def test_weights_are_kept():
    shape = L.split("h", [L.leaf(1, 3.0), L.leaf(2, 1.0)])
    cell = L.fit(shape, 81, 20, {1: 1, 2: 2})
    assert (cell.find(1).width, cell.find(2).width) == (60, 20)


def test_dump_and_parse_round_trip():
    cell = L.window(160, 45, L.preset_shape(L.BIG, [1, 2, 3]), {1: 11, 2: 12, 3: 13}, tabs=1, bar=2, ccc=3, strip=4)
    text = L.dump(cell)
    checksum, body = text.split(",", 1)
    assert checksum == L.checksum(body) and len(checksum) == 4
    back = L.parse(text)
    assert back.panes() == cell.panes()
    assert L.dump(back) == text


def test_parse_reads_tmux_json_layouts():
    data = {"V": 2, "L": {"t": "h", "w": 81, "h": 20, "x": 0, "y": 0, "c": [
        {"t": "p", "w": 40, "h": 20, "x": 0, "y": 0, "i": 0, "I": "%7"},
        {"t": "v", "w": 40, "h": 20, "x": 41, "y": 0, "c": [
            {"t": "p", "w": 40, "h": 10, "x": 41, "y": 0, "i": 1, "I": "%8"},
            {"t": "p", "w": 40, "h": 9, "x": 41, "y": 11, "i": 2, "I": "%9"}]}]}}
    cell = L.parse(json.dumps(data))
    assert cell.panes() == [7, 8, 9] and cell.find(9).y == 11


def test_parse_refuses_what_isnt_a_layout():
    for text in ("", "nonsense", "abcd,80x24", "{not json"):
        with pytest.raises(ValueError):
            L.parse(text)


def test_the_tiles_are_found_in_a_window_layout_and_shaped_back():
    cell = L.window(160, 45, L.preset_shape(L.BIG, [1, 2, 3]), {1: 11, 2: 12, 3: 13}, tabs=1, bar=2, ccc=3, strip=4)
    tiles = L.tile_cells(cell, {11, 12, 13})
    shape = L.shape_of(tiles, {11: 1, 12: 2, 13: 3})
    assert leaves(shape) == [1, 2, 3] and shape["t"] == "h"
    assert L.tile_cells(cell, {11, 3}) is None  # not one block


def test_removing_a_tile_gives_its_room_to_the_neighbours():
    shape = L.preset_shape(L.BIG, [1, 2, 3])
    assert leaves(L.remove_tile(shape, 2)) == [1, 3]
    assert L.remove_tile(L.leaf(1), 1) is None
    two = L.remove_tile(L.preset_shape(L.TWO, [1, 2]), 1)
    assert two["tile"] == 2


def test_stored_shapes_are_checked():
    good = L.dump_shape(L.preset_shape(L.GRID, [1, 2, 3]))
    assert L.load_shape(good) is not None
    for bad in (None, "", "[]", '{"t": "h", "c": [{"tile": 1}]}', '{"tile": "x"}', "nope"):
        assert L.load_shape(bad) is None


def test_the_smallest_tile():
    width, height = L.tile_area(160, 45)
    assert L.smallest_tile(L.preset_shape(L.ONE, [1]), width, height) == (width, height - 1)
    assert L.smallest_tile(None, width, height) is None
