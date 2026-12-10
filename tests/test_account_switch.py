"""Moving a conversation to another Claude account (ccc.account_switch, #416)."""
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from ccc import account_switch, profiles
from ccc.account_switch import SwitchError
from ccc.models import QueueStatus
from ccc.storage import Storage
from ccc.usage_api import ProUsage, WindowUsage

SESSION = "9219c2bb-c393-4aed-ab94-fdab69a93891"


@pytest.fixture
def storage(tmp_path):
    return Storage(tmp_path / "h.db")


@pytest.fixture
def accounts(tmp_path):
    """The default account (CLAUDE_CONFIG_DIR of the test) and two named ones, all signed in."""
    work = profiles.add("work", str(tmp_path / "claude-work"))
    home = profiles.add("home", str(tmp_path / "claude-home"))
    for folder in (profiles.default_config_dir(), work.config_dir, home.config_dir):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".credentials.json").write_text("{}")
    return {"": profiles.default_config_dir(), "work": work.config_dir, "home": home.config_dir}


def _session(config_dir, text="line\n", mtime=None, extras=True):
    main = config_dir / "projects" / "-home-user-proj" / f"{SESSION}.jsonl"
    main.parent.mkdir(parents=True, exist_ok=True)
    main.write_text(text)
    if extras:
        (main.parent / SESSION / "tool-results").mkdir(parents=True, exist_ok=True)
        (main.parent / SESSION / "tool-results" / "r.txt").write_text("result")
        (main.parent / SESSION / "subagents").mkdir(parents=True, exist_ok=True)
        (main.parent / SESSION / "subagents" / "agent-a.jsonl").write_text("sub\n")
        (config_dir / "file-history" / SESSION).mkdir(parents=True, exist_ok=True)
        (config_dir / "file-history" / SESSION / "f@v1").write_text("old")
    if mtime is not None:
        os.utime(main, (mtime, mtime))
    return main


# --- copying the session -------------------------------------------------------------------------

def test_copy_takes_transcript_tool_results_subagents_and_file_history(accounts):
    source = _session(accounts[""], mtime=1000)
    assert account_switch.copy_session(SESSION, accounts["work"]) is True
    target = accounts["work"] / "projects" / "-home-user-proj"
    assert (target / f"{SESSION}.jsonl").read_text() == "line\n"
    assert (target / SESSION / "tool-results" / "r.txt").read_text() == "result"
    assert (target / SESSION / "subagents" / "agent-a.jsonl").read_text() == "sub\n"
    assert (accounts["work"] / "file-history" / SESSION / "f@v1").read_text() == "old"
    # the copy is the newest, so ccc reads it from now on; the old one stays
    assert (target / f"{SESSION}.jsonl").stat().st_mtime > source.stat().st_mtime
    assert source.exists()


def test_copy_without_the_optional_parts(accounts):
    _session(accounts[""], extras=False)
    assert account_switch.copy_session(SESSION, accounts["work"]) is True
    assert (accounts["work"] / "projects" / "-home-user-proj" / f"{SESSION}.jsonl").exists()
    assert not (accounts["work"] / "file-history").exists()


def test_no_transcript_copies_nothing(accounts):
    assert account_switch.copy_session(SESSION, accounts["work"]) is False
    assert not (accounts["work"] / "projects").exists()


def test_there_and_back_takes_the_live_copy(accounts):
    _session(accounts[""], text="a\n", mtime=1000)
    _session(accounts["work"], text="a\nb\n", mtime=2000)  # moved to work earlier and went on there
    assert account_switch.copy_session(SESSION, accounts[""]) is True
    assert (accounts[""] / "projects" / "-home-user-proj" / f"{SESSION}.jsonl").read_text() == "a\nb\n"


# --- what may be switched ------------------------------------------------------------------------

def test_check_accepts_another_signed_in_account(storage, accounts):
    q = storage.create_queue("a", "/tmp/a", SESSION)
    account_switch.check(q, "work")
    q = storage.create_queue("b", "/tmp/b", "s2", profile="work")
    account_switch.check(q, "")  # back to the default one


@pytest.mark.parametrize("target, message", [
    ("gone", "No account 'gone'."),
    ("", "already runs under"),
])
def test_check_refuses_unknown_or_same_account(storage, accounts, target, message):
    q = storage.create_queue("a", "/tmp/a", SESSION)
    with pytest.raises(SwitchError, match=message):
        account_switch.check(q, target)


def test_check_refuses_an_account_not_signed_in(storage, accounts):
    (accounts["home"] / ".credentials.json").unlink()
    q = storage.create_queue("a", "/tmp/a", SESSION)
    with pytest.raises(SwitchError, match="it is not signed in"):
        account_switch.check(q, "home")


def test_check_refuses_other_agents(storage, accounts):
    profiles.add_command("bot", run="bot {prompt}")
    q = storage.create_queue("a", "/tmp/a", SESSION)
    with pytest.raises(SwitchError, match="not Claude Code"):
        account_switch.check(q, "bot")
    q = storage.create_queue("b", "/tmp/b", "s2", profile="bot")
    with pytest.raises(SwitchError, match="not Claude Code"):
        account_switch.check(q, "work")


def test_check_refuses_an_archived_conversation(storage, accounts):
    q = storage.create_queue("a", "/tmp/a", SESSION)
    storage.set_queue_archived(q.id, True)
    with pytest.raises(SwitchError, match="archived"):
        account_switch.check(storage.get_queue(q.id), "work")


def test_request_refuses_while_it_works_and_records_otherwise(storage, accounts):
    q = storage.create_queue("a", "/tmp/a", SESSION)
    storage.set_live_busy(q.id, True)
    with pytest.raises(SwitchError, match="working"):
        account_switch.request(storage, q.id, "work")
    storage.set_live_busy(q.id, False)
    storage.update_queue_status(q.id, QueueStatus.RUNNING)
    with pytest.raises(SwitchError, match="working"):
        account_switch.request(storage, q.id, "work")
    storage.update_queue_status(q.id, QueueStatus.PAUSED_LIMIT, next_retry_at=datetime.now() + timedelta(hours=1))
    account_switch.request(storage, q.id, "work")
    assert storage.get_queue(q.id).switch_to == "work"


def test_candidates_are_the_other_claude_accounts(accounts):
    profiles.add_command("bot", run="bot {prompt}")
    assert account_switch.candidates("") == ["home", "work"] or account_switch.candidates("") == ["work", "home"]
    assert "" in account_switch.candidates("work")
    assert "bot" not in account_switch.candidates("")
    assert "work" not in account_switch.candidates("work")


# --- may it switch by itself, and where to -------------------------------------------------------

@pytest.mark.parametrize("globally, own, expected", [
    (False, None, False), (True, None, True),
    (False, True, True), (True, True, True),
    (False, False, False), (True, False, False),
])
def test_allowed_combines_settings_and_the_conversation(storage, globally, own, expected):
    account_switch.set_globally_allowed(storage, globally)
    q = storage.create_queue("a", "/tmp/a", SESSION)
    storage.set_queue_switch_account(q.id, own)
    assert account_switch.allowed(storage, storage.get_queue(q.id)) is expected


def test_globally_off_by_default(storage):
    assert account_switch.globally_allowed(storage) is False


def _usage(*percents):
    at = datetime.now(timezone.utc) + timedelta(hours=2)
    windows = [WindowUsage(p, at) for p in percents]
    return ProUsage(five_hour=windows[0], seven_day=windows[1] if len(windows) > 1 else None, per_model=[])


def test_choose_target_takes_the_least_used_account_with_room(storage, accounts):
    q = storage.create_queue("a", "/tmp/a", SESSION, profile="work")
    usage = {"": _usage(70, 10), "home": _usage(20, 30)}
    assert account_switch.choose_target(q, usage.get, reserve=None) == "home"


def test_choose_target_skips_used_up_unknown_and_signed_out(storage, accounts):
    q = storage.create_queue("a", "/tmp/a", SESSION, profile="work")
    (accounts["home"] / ".credentials.json").unlink()
    assert account_switch.choose_target(q, {"": _usage(100, 50), "home": _usage(0)}.get, reserve=None) is None
    assert account_switch.choose_target(q, {}.get, reserve=None) is None  # usage unknown
    assert account_switch.choose_target(q, {"": _usage(40)}.get, reserve=None) == ""


def test_choose_target_keeps_the_users_reserve(storage, accounts):
    q = storage.create_queue("a", "/tmp/a", SESSION, profile="work")
    usage = {"": _usage(85), "home": _usage(90)}
    assert account_switch.choose_target(q, usage.get, reserve=80) is None
    assert account_switch.choose_target(q, usage.get, reserve=None) == ""


def test_choose_target_never_picks_another_agent(storage, accounts):
    profiles.add_command("bot", run="bot {prompt}")
    q = storage.create_queue("a", "/tmp/a", SESSION, profile="work")
    usage = {"bot": _usage(0), "": _usage(100), "home": _usage(100)}
    assert account_switch.choose_target(q, usage.get, reserve=None) is None


def test_a_fork_that_has_not_run_takes_the_session_it_forks(storage, accounts):
    _session(accounts[""])  # the session to fork lives under the default account
    q = storage.create_queue("a", "/tmp/a", "new-id", first_run_flags=["--resume", SESSION, "--fork-session"])
    assert account_switch.copy_conversation(q, accounts["work"]) is True
    assert (accounts["work"] / "projects" / "-home-user-proj" / f"{SESSION}.jsonl").exists()
    plain = storage.create_queue("b", "/tmp/b", "other-id")
    assert account_switch.copy_conversation(plain, accounts["work"]) is False
