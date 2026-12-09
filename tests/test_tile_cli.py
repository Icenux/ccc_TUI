"""`ccc tile list / resume / dismiss` (#412): a board's tiles from the shell, what a shell tile offers to run
again after a restart, taken or dismissed as with Alt+R / Alt+D."""
import argparse
import json

import pytest

from ccc import managed_sessions, tile_agents, tile_cli, tile_resume
from ccc.storage import Storage


@pytest.fixture
def storage(tmp_path):
    return Storage(tmp_path / "ccc.db")


@pytest.fixture
def board(storage, tmp_path, monkeypatch):
    queue = storage.create_queue("shop-api", str(tmp_path / "shop"), "s1")
    board = storage.create_board("Shop", 2)
    shell, conversation = storage.set_board_tiles(board.id, [(None, None, "~/projekty/web"), (None, queue.id, None)])
    monkeypatch.setattr(managed_sessions, "shell_pids", lambda: {shell.id: 100})
    monkeypatch.setattr(tile_agents, "read_processes", lambda proc=None: {})
    monkeypatch.setattr(tile_agents, "detect", lambda *a, **kw: None)
    return board, shell, conversation


def _run(storage, *argv) -> int:
    parser = argparse.ArgumentParser()
    tile_cli.add_parser(parser.add_subparsers(dest="command"))
    return tile_cli.run(storage, parser.parse_args(["tile", *argv]))


def test_list_shows_every_tile_and_what_a_shell_offers(storage, board, monkeypatch, capsys):
    _board, shell, conversation = board
    storage.set_tile_resume(shell.id, {"kind": "command", "argv": ["npm", "run", "dev"], "cwd": "/srv/web",
                                       "shell": "old/1/1"})
    monkeypatch.setattr(tile_resume, "offered", lambda tile, pid, proc=None: pid == 100)
    assert _run(storage, "list", "--json") == 0
    rows = json.loads(capsys.readouterr().out)["tiles"]
    assert [(r["id"], r["kind"], r["number"]) for r in rows] == [(shell.id, "shell", 1),
                                                                (conversation.id, "conversation", 2)]
    assert rows[0]["resume"] == {"what": "npm run dev", "command": "cd /srv/web && npm run dev"}
    assert rows[1]["conversation_name"] == "shop-api" and rows[1]["resume"] is None
    assert _run(storage, "list", "--board", "Shop") == 0
    text = capsys.readouterr().out
    assert "↻ npm run dev" in text and "shop-api" in text


def test_a_board_that_isnt_there_is_a_wrong_argument(storage, board, capsys):
    assert _run(storage, "list", "--board", "nope") == 1
    assert "no board" in capsys.readouterr().out


def test_resume_types_it_into_the_tile(storage, board, monkeypatch, capsys):
    _board, shell, _conversation = board
    storage.set_tile_resume(shell.id, {"kind": "agent", "agent": "claude", "session": "abc", "config_dir": None,
                                       "cwd": "/srv/api", "shell": "old/1/1"})
    taken = []
    monkeypatch.setattr(tile_resume, "resume", lambda storage, tile_id: taken.append(tile_id))
    assert _run(storage, "resume", str(shell.id), "--json") == 0
    assert taken == [shell.id]
    assert json.loads(capsys.readouterr().out) == {"tile": shell.id, "typed": "cd /srv/api && claude --resume abc"}


def test_resume_says_why_it_cant_with_exit_code_3(storage, board, monkeypatch, capsys):
    _board, shell, _conversation = board

    def busy(storage, tile_id):
        raise tile_resume.ResumeError("Something runs in the tile already.")

    monkeypatch.setattr(tile_resume, "resume", busy)
    assert _run(storage, "resume", str(shell.id)) == 3
    assert "Something runs" in capsys.readouterr().out
    assert _run(storage, "resume", "999") == 1


def test_dismiss_forgets_the_offer(storage, board, capsys):
    _board, shell, _conversation = board
    assert _run(storage, "dismiss", str(shell.id)) == 3  # nothing offered
    storage.set_tile_resume(shell.id, {"kind": "command", "argv": ["make"], "shell": "old/1/1"})
    assert _run(storage, "dismiss", str(shell.id)) == 0
    assert storage.find_board_tile(shell.id).resume is None
