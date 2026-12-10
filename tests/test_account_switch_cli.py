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


def test_auto_switch_of_a_conversation(storage, work, capsys):
    q = storage.create_queue("web", "/tmp/web", "s1")
    for value, expected in (("on", True), ("off", False), ("default", None)):
        assert _conv(storage, "auto-switch", "web", value) == 0
        assert storage.get_queue(q.id).switch_account is expected
    assert "as in Settings (no)" in capsys.readouterr().out
    assert _conv(storage, "auto-switch", "web", "on", caller=_agent()) == 4


def test_profile_auto_switch_shows_and_sets_the_setting(storage, capsys):
    import argparse

    from ccc import account_switch, profiles_cli

    parser = argparse.ArgumentParser()
    profiles_cli.add_parser(parser.add_subparsers(dest="command"))
    assert profiles_cli.run(parser.parse_args(["profile", "auto-switch", "on"]), storage) == 0
    assert account_switch.globally_allowed(storage)
    assert "moves a conversation" in capsys.readouterr().out
    profiles_cli.run(parser.parse_args(["profile", "auto-switch"]), storage)
    assert account_switch.globally_allowed(storage)
    profiles_cli.run(parser.parse_args(["profile", "auto-switch", "off"]), storage)
    assert not account_switch.globally_allowed(storage)
    # an agent may look, not set it
    assert profiles_cli.run(parser.parse_args(["profile", "auto-switch", "on"]), storage, _agent()) == 4
    assert not account_switch.globally_allowed(storage)
    assert profiles_cli.run(parser.parse_args(["profile", "auto-switch"]), storage, _agent()) == 0
