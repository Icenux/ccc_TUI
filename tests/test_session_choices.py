"""#430: what the user set inside a conversation's Claude Code (/model, /remote-control, /mcp) is not overwritten
by ccc when it starts the conversation's `claude` again."""
import json
from pathlib import Path

import pytest

from ccc import managed_sessions as ms
from ccc import mcp_servers, session_choices, transcript
from ccc.models import DeliveryMode, Queue
from ccc.session_choices import Choices


def _command(name):
    return (f"<command-name>/{name}</command-name>\n            <command-message>{name}</command-message>\n"
            "            <command-args></command-args>")


def _system(text):
    return {"type": "system", "subtype": "local_command", "content": text}


def _user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def _transcript(tmp_path, *entries):
    path = tmp_path / "s.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    return path


@pytest.mark.parametrize("answer, flag", [
    ("Set model to `Fable 5.2` and saved as your default for new sessions", "fable"),
    ("Set model to `Opus 5.5 (1M context)` and saved as your default for new sessions", "opus[1m]"),
    ("Set model to opus", "opus"),
    ("\x1b[1mSet model to sonnet\x1b[22m", "sonnet"),
    ("Set model to claude-haiku-5-5", "claude-haiku-5-5"),
    ("Set model to `Default (recommended)`", ""),
    ("Kept model as Opus", None),
])
def test_model_answer_becomes_the_flag(answer, flag):
    assert session_choices.model_flag(answer) == flag


def test_the_last_choices_win(tmp_path):
    path = _transcript(
        tmp_path,
        _system(_command("model")), _system("<local-command-stdout>Set model to opus</local-command-stdout>"),
        _user("hello"),
        # The older format: command and answer in user messages.
        _user(_command("model")),
        _user("<local-command-stdout>Set model to `Fable 5.2` and saved as your default</local-command-stdout>"),
        _system(_command("remote-control")),
        _system("<local-command-stdout>Remote Control disconnected.</local-command-stdout>"),
    )
    assert session_choices.read(path) == Choices(model="fable", remote_control=False)


def test_remote_control_turned_on_again(tmp_path):
    path = _transcript(
        tmp_path,
        _system(_command("remote-control")),
        _system("<local-command-stdout>Remote Control disconnected.</local-command-stdout>"),
        _system(_command("remote-control")),
    )
    assert session_choices.read(path).remote_control is True


def test_a_quoted_command_is_not_a_choice(tmp_path):
    """The words in an assistant's answer or in a tool's output are not the user's slash command."""
    path = _transcript(tmp_path, {"type": "assistant", "message": {"content": [
        {"type": "text", "text": _command("model") + "<local-command-stdout>Set model to haiku</local-command-stdout>"}]}})
    assert session_choices.read(path) == Choices()


def test_nothing_changed_keeps_the_flags(tmp_path):
    assert session_choices.read(_transcript(tmp_path, _user("hi"))) == Choices()
    assert session_choices.read(None) == Choices()
    assert session_choices.read(tmp_path / "missing.jsonl") == Choices()
    assert session_choices.apply(["--model", "haiku"], Choices()) == ["--model", "haiku"]


def test_apply_replaces_or_drops_the_model():
    assert session_choices.apply(["--model", "haiku", "--effort", "high"], Choices(model="fable")) == [
        "--effort", "high", "--model", "fable"]
    assert session_choices.apply(["--model", "haiku"], Choices(model="")) == []
    assert session_choices.apply(["--effort", "high"], Choices(model="opus")) == ["--effort", "high", "--model", "opus"]


def _queue(**kw):
    base = {"id": 7, "name": "my conv", "project_path": "/tmp/p", "session_id": "sid-1",
            "delivery_mode": DeliveryMode.REMOTE_CONTROL, "launch_flags": ["--model", "haiku"]}
    base.update(kw)
    return Queue(**base)


def test_resume_keeps_the_users_model_and_remote_control(tmp_path, monkeypatch):
    path = _transcript(
        tmp_path,
        _system(_command("model")), _system("<local-command-stdout>Set model to `Fable 5.2`</local-command-stdout>"),
        _system(_command("remote-control")),
        _system("<local-command-stdout>Remote Control disconnected.</local-command-stdout>"),
    )
    monkeypatch.setattr(transcript, "find_transcript_path", lambda sid: path if sid == "sid-1" else None)
    assert ms.build_interactive_command(_queue(), has_transcript=True) == [
        "claude", "--resume", "sid-1", "--model", "fable"]
    # A conversation started without remote control that the user switched it on in.
    path.write_text(json.dumps(_system(_command("remote-control"))) + "\n", encoding="utf-8")
    assert ms.build_interactive_command(_queue(delivery_mode=DeliveryMode.INTERACTIVE), has_transcript=True) == [
        "claude", "--resume", "sid-1", "--remote-control", "my conv", "--model", "haiku"]


def test_a_new_session_reads_no_transcript(monkeypatch):
    monkeypatch.setattr(transcript, "find_transcript_path", lambda sid: pytest.fail("no transcript to read"))
    assert ms.build_interactive_command(_queue(), has_transcript=False) == [
        "claude", "--session-id", "sid-1", "--remote-control", "my conv", "--model", "haiku"]


def test_servers_switched_off_in_mcp_are_not_handed_over(tmp_path, monkeypatch):
    home = tmp_path / "cfg"
    home.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    project = tmp_path / "proj"
    project.mkdir()
    (home / ".claude.json").write_text(json.dumps({
        "mcpServers": {"a": {"command": "x"}, "b": {"command": "y"}},
        "projects": {str(project): {"disabledMcpServers": ["b"]}},
    }), encoding="utf-8")
    assert mcp_servers.switched_off(str(project)) == {"b"}
    assert mcp_servers.switched_off(str(tmp_path)) == set()
    flags = mcp_servers.resolve_flags(["--ccc-mcp=a,b"], str(project))
    assert flags[0] == "--strict-mcp-config"
    assert json.loads(Path(flags[2]).read_text()) == {"mcpServers": {"a": {"command": "x"}}}
