import json

import pytest

from ccc import statusline
from ccc.storage import Storage


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "ccc.db"))


def _input(session="s1", percent=42.5, tokens=85000, window=200000, model=None):
    data = {"session_id": session, "context_window": {
        "used_percentage": percent, "total_input_tokens": tokens, "context_window_size": window}}
    if model is not None:
        data["model"] = model
    return json.dumps(data)


def test_parse_reads_the_context_of_a_session():
    assert statusline.parse(_input()) == ("s1", 42.5, 85000, 200000, None)


def test_parse_reads_the_model_name():
    assert statusline.parse(_input(model={"id": "claude-opus-4-7", "display_name": "Opus 4.7"}))[4] == "Opus 4.7"
    assert statusline.parse(_input(model={"id": "claude-opus-4-7"}))[4] == "claude-opus-4-7"
    assert statusline.parse(_input(model="nonsense"))[4] is None


def test_parse_ignores_input_without_a_fill():
    assert statusline.parse(_input(percent=None)) is None  # no messages yet
    assert statusline.parse('{"session_id": "s1"}') is None
    assert statusline.parse("not json") is None
    assert statusline.parse("") is None


def test_run_stores_the_context_with_the_conversation(storage, tmp_path, capsys):
    q = storage.create_queue("shop", str(tmp_path), "s1")

    assert statusline.run(storage.db_path, _input()) == 0

    found = storage.find_queue(q.id)
    assert (found.context_percent, found.context_tokens, found.context_window) == (42.5, 85000, 200000)
    assert capsys.readouterr().out == "ctx 42 %\n"


def test_run_ignores_an_unknown_session(storage, tmp_path):
    q = storage.create_queue("shop", str(tmp_path), "s1")
    assert statusline.run(storage.db_path, _input(session="other")) == 0
    assert storage.find_queue(q.id).context_percent is None


def test_run_hands_over_to_the_users_own_status_line(storage, tmp_path, capsys):
    storage.create_queue("shop", str(tmp_path), "s1")

    statusline.run(storage.db_path, _input(), then="python3 -c \"import sys,json; print('mine', json.load(sys.stdin)['session_id'])\"")

    assert capsys.readouterr().out == "mine s1\n"


def test_run_never_fails_on_garbage(tmp_path):
    assert statusline.run(str(tmp_path / "missing.db"), "garbage", then="false") == 0


# --- connecting it from Settings → Accounts -------------------------------------------


def _settings(folder):
    return json.loads((folder / "settings.json").read_text())


def test_connect_without_a_settings_file_and_disconnect_again(tmp_path):
    folder = tmp_path / ".claude"
    assert statusline.state(folder) == (False, "")
    assert statusline.connect(folder, ccc="/opt/ccc/bin/ccc") == ""
    assert _settings(folder)["statusLine"] == {"type": "command", "command": "/opt/ccc/bin/ccc statusline"}
    assert statusline.is_connected(folder) is True
    assert oct((folder / "settings.json").stat().st_mode & 0o777) == "0o600"
    assert statusline.disconnect(folder) == ""
    assert "statusLine" not in _settings(folder)
    assert statusline.is_connected(folder) is False


def test_connect_keeps_the_users_own_line_and_the_other_settings(tmp_path):
    folder = tmp_path / ".claude"
    folder.mkdir()
    (folder / "settings.json").write_text(json.dumps({
        "model": "opus", "statusLine": {"type": "command", "command": "~/.claude/my line.sh", "padding": 0}}))
    assert statusline.connect(folder, ccc="ccc") == "~/.claude/my line.sh"
    data = _settings(folder)
    assert data["model"] == "opus" and data["statusLine"]["padding"] == 0
    assert data["statusLine"]["command"] == "ccc statusline --then '~/.claude/my line.sh'"
    assert statusline.state(folder) == (True, "~/.claude/my line.sh")
    statusline.connect(folder, ccc="ccc")  # twice: not wrapped in itself
    assert _settings(folder)["statusLine"]["command"] == "ccc statusline --then '~/.claude/my line.sh'"
    assert statusline.disconnect(folder) == "~/.claude/my line.sh"
    assert _settings(folder)["statusLine"] == {"type": "command", "command": "~/.claude/my line.sh", "padding": 0}


def test_a_broken_settings_file_is_left_alone(tmp_path):
    folder = tmp_path / ".claude"
    folder.mkdir()
    (folder / "settings.json").write_text("{not json")
    assert statusline.is_connected(folder) is None
    with pytest.raises(statusline.SetupError):
        statusline.connect(folder, ccc="ccc")
    assert (folder / "settings.json").read_text() == "{not json"
