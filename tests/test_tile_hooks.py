"""Claude Code's hooks as the first source of a shell tile's agent state (#410, ccc.tile_hooks)."""
from __future__ import annotations

import json
import os

import pytest

from ccc import cli, integration_cli, tile_agents, tile_hooks

NOW = 1_800_000_000.0


def _event(name, **more):
    return json.dumps({"hook_event_name": name, "session_id": "s1", **more})


@pytest.mark.parametrize("raw, state", [
    (_event("UserPromptSubmit", prompt="hi"), "working"),
    (_event("Notification", notification_type="permission_prompt"), "blocked"),
    (_event("PermissionRequest", tool_name="Bash"), "blocked"),
    (_event("Notification", notification_type="elicitation_dialog"), "blocked"),
    (_event("Notification", notification_type="agent_needs_input"), "blocked"),
    (_event("Notification", notification_type="idle_prompt"), "idle"),
    (_event("Stop"), "idle"),
])
def test_the_hook_keeps_what_the_event_says_for_its_tile(raw, state):
    assert tile_hooks.record(raw, {"CCC_TILE": "5"}, now=NOW)
    kept = tile_hooks.read(5)
    assert kept["state"] == state and kept["session_id"] == "s1" and kept["at"] == NOW


@pytest.mark.parametrize("raw, env", [
    (_event("Stop"), {}),  # not in a shell tile: nothing at all
    (_event("Stop"), {"CCC_TILE": "x"}),
    ("not json", {"CCC_TILE": "5"}),
    ("[]", {"CCC_TILE": "5"}),
    (_event("PreToolUse"), {"CCC_TILE": "5"}),
    (_event("Notification", notification_type="auth_success"), {"CCC_TILE": "5"}),
])
def test_the_hook_keeps_nothing_it_has_no_use_for(raw, env):
    assert not tile_hooks.record(raw, env, now=NOW)
    assert tile_hooks.read(5) is None


def test_ccc_tile_hook_never_fails_or_prints(monkeypatch, capsys):
    monkeypatch.setenv("CCC_TILE", "6")
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(_event("Stop")))
    with pytest.raises(SystemExit) as end:
        cli.main(["tile-hook"])
    assert end.value.code == 0 and tile_hooks.read(6)["state"] == "idle"
    monkeypatch.setattr(tile_hooks, "record", lambda raw: 1 / 0)
    assert integration_cli.hook("{}") == 0
    assert capsys.readouterr() == ("", "")


def test_an_event_counts_while_it_is_fresh():
    hook = {"state": "blocked", "session_id": "s1", "at": NOW}
    assert tile_hooks.fresh(hook, "s1", NOW - 5, now=NOW + 1)
    assert tile_hooks.fresh(hook, None, None, now=NOW + 1)
    assert not tile_hooks.fresh(hook, "s1", NOW + 2, now=NOW + 3)  # the agent wrote about itself since
    assert not tile_hooks.fresh(hook, "other", None, now=NOW + 1)  # another session in the tile now
    assert not tile_hooks.fresh(hook, "s1", None, now=NOW + tile_hooks.FRESH_SECONDS + 1)
    assert not tile_hooks.fresh(None, "s1", None)


# --- the detector ------------------------------------------------------------------

def _claude(tmp_path, status, written):
    """A /proc with a shell (100) running claude (101) whose sessions file says `status`, written at `written`."""
    proc = tmp_path / "proc"
    config = tmp_path / "claude-config"
    for pid, ppid, comm in ((100, 1, "zsh"), (101, 100, "claude")):
        (proc / str(pid)).mkdir(parents=True)
        (proc / str(pid) / "stat").write_text(f"{pid} ({comm}) S {ppid} 0 0")
        (proc / str(pid) / "cmdline").write_bytes(comm.encode() + b"\0")
        (proc / str(pid) / "environ").write_bytes(f"CLAUDE_CONFIG_DIR={config}\0".encode())
    sessions = config / "sessions" / "101.json"
    sessions.parent.mkdir(parents=True)
    sessions.write_text(json.dumps({"status": status, "sessionId": "s1"}))
    os.utime(sessions, (written, written))
    return proc


def test_a_fresh_hook_event_decides_over_the_sessions_file(tmp_path, monkeypatch):
    proc = _claude(tmp_path, "busy", NOW - 10)
    monkeypatch.setattr(tile_agents, "_turn_finished", lambda session: False)
    monkeypatch.setattr(tile_hooks.time, "time", lambda: NOW + 1)
    tile_hooks.record(_event("Notification", notification_type="permission_prompt"), {"CCC_TILE": "3"}, now=NOW)
    found = tile_agents.detect(100, lambda: "", proc=proc, tile_id=3)
    assert (found.state, found.rule) == (tile_agents.BLOCKED, "hook: permission_prompt")
    # Without the tile (or without hooks) the sessions file decides, as before.
    assert tile_agents.detect(100, lambda: "", proc=proc).state == tile_agents.WORKING


def test_the_sessions_file_wins_once_it_is_newer(tmp_path, monkeypatch):
    proc = _claude(tmp_path, "busy", NOW + 5)  # approved: Claude Code works on and wrote so
    monkeypatch.setattr(tile_agents, "_turn_finished", lambda session: False)
    monkeypatch.setattr(tile_hooks.time, "time", lambda: NOW + 6)
    tile_hooks.record(_event("Notification", notification_type="permission_prompt"), {"CCC_TILE": "3"}, now=NOW)
    assert tile_agents.detect(100, lambda: "", proc=proc, tile_id=3).state == tile_agents.WORKING


def test_a_new_shell_forgets_the_old_hook_event():
    from ccc import managed_sessions

    tile_hooks.record(_event("Stop"), {"CCC_TILE": "4"}, now=NOW)
    command = managed_sessions.shell_command(4)
    assert command[:2] == ["env", "CCC_TILE=4"] and tile_hooks.read(4) is None


# --- install -----------------------------------------------------------------------

def _settings(folder):
    return json.loads((folder / "settings.json").read_text())


def test_install_adds_the_hooks_and_keeps_everything_else(tmp_path):
    own = {"matcher": "Bash", "hooks": [{"type": "command", "command": "my-check"}]}
    (tmp_path / "settings.json").write_text(json.dumps({"model": "x", "hooks": {"Stop": [own]}}))
    assert tile_hooks.install(tmp_path, ccc="/opt/ccc") == ["UserPromptSubmit", "PermissionRequest", "Notification", "Stop"]
    data = _settings(tmp_path)
    assert data["model"] == "x" and data["hooks"]["Stop"][0] == own
    ours = data["hooks"]["Stop"][1]["hooks"][0]
    assert ours == {"type": "command", "command": '[ -z "$CCC_TILE" ] || /opt/ccc tile-hook'}
    assert data["hooks"]["Notification"][0]["matcher"].startswith("permission_prompt|")
    assert tile_hooks.installed(tmp_path) == ["UserPromptSubmit", "PermissionRequest", "Notification", "Stop"]
    tile_hooks.install(tmp_path, ccc="/new/ccc")  # again: replaced, not doubled
    data = _settings(tmp_path)
    assert len(data["hooks"]["Stop"]) == 2 and "/new/ccc" in data["hooks"]["Stop"][1]["hooks"][0]["command"]


def test_uninstall_leaves_the_users_own_hooks(tmp_path):
    own = {"hooks": [{"type": "command", "command": "my-check"}]}
    (tmp_path / "settings.json").write_text(json.dumps({"hooks": {"Stop": [own]}}))
    tile_hooks.install(tmp_path, ccc="ccc")
    assert sorted(tile_hooks.uninstall(tmp_path)) == ["Notification", "PermissionRequest", "Stop", "UserPromptSubmit"]
    assert _settings(tmp_path) == {"hooks": {"Stop": [own]}}
    before = (tmp_path / "settings.json").stat().st_mtime_ns
    assert tile_hooks.uninstall(tmp_path) == []
    assert (tmp_path / "settings.json").stat().st_mtime_ns == before


def test_uninstall_removes_an_emptied_hooks_key(tmp_path):
    tile_hooks.install(tmp_path, ccc="ccc")
    tile_hooks.uninstall(tmp_path)
    assert _settings(tmp_path) == {}


def test_the_hook_command_does_nothing_outside_a_tile(tmp_path):
    import subprocess

    marker = tmp_path / "ran"
    fake = tmp_path / "ccc"
    fake.write_text(f"#!/bin/sh\ntouch {marker}\n")
    fake.chmod(0o755)
    command = tile_hooks.hook_command(ccc=str(fake))
    env = {k: v for k, v in os.environ.items() if k != "CCC_TILE"}
    assert subprocess.run(["sh", "-c", command], env=env).returncode == 0 and not marker.exists()
    assert subprocess.run(["sh", "-c", command], env={**env, "CCC_TILE": "2"}).returncode == 0 and marker.exists()


def test_ccc_integration_install_status_uninstall(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("CCC_PROFILES_FILE", str(tmp_path / "profiles.json"))
    for action in ("status", "install", "status", "uninstall", "uninstall"):
        with pytest.raises(SystemExit) as end:
            cli.main(["integration", action, "claude"])
        assert end.value.code == 0
    out = capsys.readouterr().out.splitlines()
    assert "not installed" in out[0]
    assert "added ccc's hooks" in out[1] and "UserPromptSubmit, PermissionRequest, Notification, Stop" in out[1]
    assert "installed (" in out[3]
    assert "took ccc's hooks out" in out[4] and "nothing changed" in out[5]


def test_a_broken_settings_file_is_left_alone(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("CCC_PROFILES_FILE", str(tmp_path / "profiles.json"))
    (tmp_path / "settings.json").write_text("{broken")
    with pytest.raises(SystemExit) as end:
        cli.main(["integration", "install", "claude"])
    assert end.value.code == 1 and (tmp_path / "settings.json").read_text() == "{broken"
    assert "can't change" in capsys.readouterr().err
