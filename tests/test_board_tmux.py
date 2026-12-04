"""Boards in a real tmux (#264, ccc.board_tmux): a private tmux server per
test stands in for ccc's own — ccc's pane and key strip run `sleep`, so do
the tiles, the tabs and the bar."""
import os
import shutil
import subprocess
import time

import pytest

from ccc import board_layout, board_tmux, managed_sessions
from ccc.models import DeliveryMode
from ccc.storage import Storage

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")

SLEEP = "sleep 600"


@pytest.fixture
def server(tmux_dir, monkeypatch):
    socket = os.path.join(tmux_dir, "ccc")
    tmux = ["tmux", "-S", socket, "-f", os.devnull]
    subprocess.run([*tmux, "new-session", "-d", "-s", "ccc", "-x", "160", "-y", "45", SLEEP], check=True)
    main = subprocess.run([*tmux, "display-message", "-p", "-t", "ccc", "#{pane_id}"],
                          capture_output=True, text=True).stdout.strip()
    strip = subprocess.run([*tmux, "split-window", "-v", "-f", "-l", "1", "-d", "-t", main, "-P", "-F", "#{pane_id}",
                            SLEEP], capture_output=True, text=True).stdout.strip()
    subprocess.run([*tmux, "set-option", "-p", "-t", strip, "@ccc-strip", "1"])
    monkeypatch.setenv("TMUX", f"{socket},1,0")
    monkeypatch.setenv("TMUX_PANE", main)
    monkeypatch.setattr(board_tmux, "tile_command", lambda tile, keys=None: SLEEP)
    monkeypatch.setattr(board_tmux, "tabs_command", lambda db: SLEEP)
    monkeypatch.setattr(board_tmux, "bar_command", lambda db: SLEEP)
    monkeypatch.setattr(managed_sessions, "end_shell", lambda tile_id: None)
    board_tmux.set_main_pane(main)
    yield main, strip
    subprocess.run([*tmux, "kill-server"], capture_output=True)


@pytest.fixture
def storage(tmp_path):
    storage = Storage(tmp_path / "x.db")
    for n in range(1, 5):
        storage.create_queue(f"q{n}", str(tmp_path / f"p{n}"), f"s{n}", delivery_mode=DeliveryMode.INTERACTIVE)
    return storage


def tmux(*args):
    return board_tmux._out(*args)


def geometry(window):
    rows = tmux("list-panes", "-t", window, "-F", "#{pane_id} #{pane_left} #{pane_top} #{pane_width} #{pane_height}")
    return {p: tuple(map(int, rest)) for p, *rest in (line.split() for line in rows.splitlines())}


def make_board(storage, name="shop", queues=(1, 2, 3), preset=board_layout.BIG):
    board = storage.create_board(name, preset)
    storage.set_board_tiles(board.id, [(None, q, None) for q in queues])
    return board


def test_showing_a_board_moves_ccc_and_its_strip_into_the_board(server, storage):
    main, strip = server
    board = make_board(storage)
    assert board_tmux.show(storage, board.id, storage.db_path)
    window = board_tmux.board_windows()[board.id]
    assert board_tmux.window_of(main) == window and board_tmux.window_of(strip) == window
    assert board_tmux.shown_board() == board.id
    sizes = geometry(window)
    assert sizes[main][2] == board_layout.SIDEBAR_COLUMNS
    assert sizes[strip][2] == 160 and sizes[strip][3] == 1
    tiles = board_tmux.tile_panes(window)
    assert len(tiles) == 3
    first = sizes[tiles[storage.board_tiles(board.id)[0].id]]
    assert first[0] == board_layout.SIDEBAR_COLUMNS + 1  # big + 2: the first tile on the left
    assert storage.find_board(board.id).is_open
    assert "M-0" in tmux("show-options", "-sv", board_tmux.BOUND_OPTION).split()


def test_hiding_puts_ccc_back_and_the_board_goes_on(server, storage):
    main, strip = server
    board = make_board(storage)
    board_tmux.show(storage, board.id, storage.db_path)
    assert board_tmux.hide(storage)
    window = board_tmux.board_windows()[board.id]
    home = board_tmux.window_of(main)
    assert home != window and board_tmux.window_of(strip) == home
    assert board_tmux.shown_board() is None
    assert len(board_tmux.tile_panes(window)) == 3  # still running in the background
    assert not board_tmux.hide(storage)  # nothing shown: nothing to do
    assert tmux("show-options", "-sv", board_tmux.BOUND_OPTION) == ""


def test_switching_between_open_boards(server, storage):
    main, _strip = server
    shop = make_board(storage, "shop", (1, 2))
    night = make_board(storage, "night", (3,))
    board_tmux.show(storage, shop.id, storage.db_path)
    board_tmux.show(storage, night.id, storage.db_path)
    assert board_tmux.shown_board() == night.id
    assert [b.id for b in board_tmux.open_boards(storage)] == [shop.id, night.id]
    assert board_tmux.neighbour(storage, 1) == shop.id
    board_tmux.show(storage, board_tmux.neighbour(storage, 1), storage.db_path)
    assert board_tmux.shown_board() == shop.id
    assert len(board_tmux.tile_panes(board_tmux.board_windows()[night.id])) == 1


def test_editing_the_board_is_followed_by_its_window(server, storage):
    board = make_board(storage, queues=(1, 2))
    board_tmux.show(storage, board.id, storage.db_path)
    window = board_tmux.board_windows()[board.id]
    tiles = storage.board_tiles(board.id)
    storage.set_board_tiles(board.id, [(tiles[1].id, 2, None), (None, 4, None), (None, None, "~")])
    board_tmux.sync(storage, board.id)
    have = board_tmux.tile_panes(window)
    assert set(have) == {t.id for t in storage.board_tiles(board.id)}
    numbers = {tmux("show-options", "-pqv", "-t", pane, board_tmux.TILE_NUMBER_OPTION) for pane in have.values()}
    assert numbers == {"1", "2", "3"}
    board_tmux.remove_tile(storage, storage.board_tiles(board.id)[0].id)
    assert len(board_tmux.tile_panes(window)) == 2
    assert [t.position for t in storage.board_tiles(board.id)] == [1, 2]


def test_moved_and_resized_tiles_are_kept(server, storage):
    board = make_board(storage, preset=board_layout.BIG)
    board_tmux.show(storage, board.id, storage.db_path)
    window = board_tmux.board_windows()[board.id]
    first, second, third = (t.id for t in storage.board_tiles(board.id))
    panes = board_tmux.tile_panes(window)
    board_tmux._tmux("select-pane", "-t", panes[first])
    assert board_tmux.swap(window, "right")
    assert board_tmux.capture(storage, board.id)
    assert storage.board_tiles(board.id)[0].id != first  # the one moved left is number 1 now
    board_tmux._tmux("resize-pane", "-t", board_tmux.tile_panes(window)[first], "-x", "90")
    board_tmux.capture(storage, board.id)
    shape = board_layout.load_shape(storage.find_board(board.id).shape)
    assert shape is not None and sorted(board_layout.shape_tiles(shape)) == sorted([first, second, third])
    board_tmux.relayout(storage, board.id)  # laid out again: the user's shape, not the preset's
    assert abs(geometry(window)[board_tmux.tile_panes(window)[first]][2] - 90) <= 1


def test_out_of_place_panes_are_put_back(server, storage):
    main, _strip = server
    board = make_board(storage)
    board_tmux.show(storage, board.id, storage.db_path)
    window = board_tmux.board_windows()[board.id]
    tabs = board_tmux._flagged(window, board_tmux.TABS_OPTION)
    board_tmux._tmux("resize-pane", "-t", tabs, "-y", "5")
    assert board_tmux.out_of_place(window)
    board_tmux.tidy(storage, board.id)
    assert not board_tmux.out_of_place(window)
    assert storage.find_board(board.id).shape is None  # not taken for the user's arrangement


def test_closing_a_tab(server, storage):
    main, strip = server
    board = make_board(storage)
    board_tmux.show(storage, board.id, storage.db_path)
    board_tmux.close(storage, board.id)
    assert board.id not in board_tmux.board_windows()
    assert board_tmux.window_of(strip) == board_tmux.window_of(main)
    assert not storage.find_board(board.id).is_open
    storage.update_board(board.id, is_open=True)  # open when tmux itself went away (a reboot)
    board_tmux.reopen(storage)
    assert board.id in board_tmux.board_windows()


def test_focus_and_the_layout_mode(server, storage):
    main, _strip = server
    board = make_board(storage)
    board_tmux.show(storage, board.id, storage.db_path)
    window = board_tmux.board_windows()[board.id]
    assert board_tmux.focus_tile(board.id, number=2)
    assert board_tmux.active_tile(window) == storage.board_tiles(board.id)[1].id
    assert board_tmux.pane_queue(board_tmux.tile_panes(window)[board_tmux.active_tile(window)]) == 2
    board_tmux.set_layout_mode(True, window)
    assert board_tmux.layout_mode(window)
    board_tmux.set_layout_mode(False, window)
    assert not board_tmux.layout_mode(window)
    assert board_tmux.zoom_main(True) and not board_tmux.relayout(storage, board.id)  # zoomed: later
    assert board_tmux.zoom_main(False)


def test_the_colours_are_the_themes():
    from ccc.tui import theme

    assert (board_tmux.BORDER_COLOR, board_tmux.ACCENT) == (theme.TMUX_FRAME, theme.TMUX_ACCENT)


def test_key_bindings_use_the_users_keys():
    from ccc import keymap

    keys = keymap.defaults() | {"board.layout_mode": "alt+l", "board.next": "ctrl+right"}
    bound = [b[2] for b in board_tmux.key_bindings("%0", "/db", keys)]
    assert "M-l" in bound and "C-Right" in bound and "M-b" not in bound
    assert bound[0] == "M-0" and "M-9" in bound
    table = [b[3] for b in board_tmux.layout_bindings("/db", keys)]
    assert {"1", "9", "Left", "S-Left", "C-Left", "z", "Escape", "M-l"} <= set(table)


def test_the_keyboard_stays_in_ccc_or_goes_on_into_a_tile(server, storage):
    main, _strip = server
    shop = make_board(storage, "shop", (1, 2))
    night = make_board(storage, "night", (3,))
    board_tmux.show(storage, shop.id, storage.db_path)
    assert tmux("display-message", "-p", "-t", main, "#{pane_active}") == "1"  # B pressed in ccc: ccc keeps it
    board_tmux.focus_tile(shop.id, number=2)
    board_tmux.show(storage, night.id, storage.db_path)  # Ctrl+PgDn in a tile
    window = board_tmux.board_windows()[night.id]
    assert board_tmux.active_tile(window) == storage.board_tiles(night.id)[0].id


def test_a_tmux_that_hangs_or_is_gone_is_a_failed_command(monkeypatch):
    def hangs(*args, **kwargs):
        raise subprocess.TimeoutExpired("tmux", 5)

    monkeypatch.setattr(board_tmux.subprocess, "run", hangs)
    assert board_tmux._tmux("list-panes").returncode != 0
    assert board_tmux._out("list-panes") == ""
    monkeypatch.undo()
    monkeypatch.setattr(board_tmux.tmux, "binary", lambda: "/nonexistent/tmux")
    assert board_tmux._tmux("list-panes").returncode != 0


NASTY = """/tmp/my "quoted" dir/it's $HOME \\ here.db"""


def test_a_command_quoted_for_tmux_survives_being_parsed_twice(server):
    import shlex

    # As key_bindings nests them: a command line inside a command line. Without the "$": tmux 3.4 hands a
    # nested command "\$" for it however it is quoted ("\$" and '$' were both tried; 3.8 gives "$").
    nasty = NASTY.replace("$", "")
    inner = f"set-option -s @ccc-test {shlex.quote(nasty)}"
    assert board_tmux._tmux("if-shell", "-F", "1", f"if-shell -F 1 {board_tmux._tmux_quoted(inner)}").returncode == 0
    assert tmux("show-option", "-sv", "@ccc-test") == nasty


def test_the_switch_key_binds_with_a_path_that_needs_quoting(server):
    main, _strip = server
    binding = board_tmux.key_bindings(main, NASTY)[0]
    assert board_tmux._tmux(*binding).returncode == 0
    assert "focus" in tmux("list-keys", "-T", "root", binding[2])
