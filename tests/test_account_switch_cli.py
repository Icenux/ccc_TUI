"""`ccc conversation account` (#416)."""
import json

import pytest

from ccc import profiles
from ccc.storage import Storage
from test_agent_cli import Clock, _agent, _conv


@pytest.fixture
def storage(tmp_path):
    return Storage(tmp_path / "ccc.db")


@pytest.fixture
def work(tmp_path):
    for folder in (profiles.default_config_dir(), tmp_path / "claude-work"):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".credentials.json").write_text("{}")
    return profiles.add("work", str(tmp_path / "claude-work"))


def test_account_asks_the_daemon_to_switch(storage, work, capsys):
    q = storage.create_queue("web", "/tmp/web", "s1")
    assert _conv(storage, "account", str(q.id), "work") == 0
    assert storage.get_queue(q.id).switch_to == "work"
    assert "moves to 'work'" in capsys.readouterr().out


def test_account_default_is_the_one_ccc_was_started_with(storage, work):
    q = storage.create_queue("web", "/tmp/web", "s1", profile="work")
    assert _conv(storage, "account", "web", "default") == 0
    assert storage.get_queue(q.id).switch_to == ""


def test_account_wait_reports_the_daemons_result(storage, work, capsys):
    q = storage.create_queue("web", "/tmp/web", "s1")

    def daemon(_now):
        storage.set_queue_profile(q.id, "work")
        storage.clear_account_switch(q.id)

    assert _conv(storage, "account", "web", "work", "--wait", "--json", clock=Clock(daemon)) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == {
        "conversation": q.id, "account": "work", "done": True}


def test_account_wait_says_when_it_could_not(storage, work, capsys):
    q = storage.create_queue("web", "/tmp/web", "s1")
    assert _conv(storage, "account", "web", "work", "--wait", clock=Clock(lambda _n: storage.clear_account_switch(q.id))) == 3
    assert _conv(storage, "account", "web", "work", "--wait", "--timeout", "5") == 2


def test_account_refuses_wrong_targets_and_agents(storage, work, capsys):
    q = storage.create_queue("web", "/tmp/web", "s1")
    assert _conv(storage, "account", "web", "gone") == 1
    assert "No account 'gone'." in capsys.readouterr().out
    assert _conv(storage, "account", "web", "default") == 1  # it is there already
    assert _conv(storage, "account", "web", "work", caller=_agent()) == 4
    assert storage.get_queue(q.id).switch_to is None
