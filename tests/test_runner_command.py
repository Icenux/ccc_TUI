import json

from ccc.runner import build_command


def test_legacy_queue_command_unchanged():
    assert build_command("sid", "hi", False) == [
        "claude", "--session-id", "sid", "-p", "--output-format", "json", "--dangerously-skip-permissions", "--", "hi",
    ]
    assert build_command("sid", "hi", True)[1:3] == ["--resume", "sid"]


def test_launch_flags_replace_legacy_permission_flag():
    cmd = build_command("sid", "hi", True, ["--permission-mode", "plan", "--model", "haiku"])
    assert "--dangerously-skip-permissions" not in cmd
    assert cmd[-6:] == ["--permission-mode", "plan", "--model", "haiku", "--", "hi"]


def test_a_prompt_that_starts_with_a_dash_is_not_an_option():
    cmd = build_command("sid", "- item one\n- item two", False, ["--model", "haiku"])
    assert cmd[-2:] == ["--", "- item one\n- item two"] and cmd.count("--") == 1


def test_first_run_flags_that_pick_the_session_drop_own_session_flag():
    cmd = build_command("placeholder", "hi", False, [], ["--resume", "orig", "--fork-session"])
    assert cmd[:4] == ["claude", "--resume", "orig", "--fork-session"]
    assert "placeholder" not in cmd
    cmd = build_command("placeholder", "hi", False, [], ["--from-pr", "42"])
    assert cmd[:3] == ["claude", "--from-pr", "42"] and "placeholder" not in cmd


async def test_execute_gives_permission_tool_a_long_mcp_timeout(monkeypatch):
    import asyncio

    from ccc import runner

    seen = {}

    class FakeProc:
        returncode = 0

        async def communicate(self):
            return b'{"is_error": false, "result": "ok", "session_id": "s"}', b""

    async def fake_exec(*args, cwd=None, stdout=None, stderr=None, env=None):
        seen["env"] = env
        return FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    await runner.execute("/tmp", "s", "hi", False, ["--permission-prompt-tool", "mcp__ccc__approve"])
    assert int(seen["env"]["MCP_TOOL_TIMEOUT"]) >= 7 * 24 * 3600 * 1000
    await runner.execute("/tmp", "s", "hi", False, ["--model", "haiku"])
    assert seen["env"] is None or "MCP_TOOL_TIMEOUT" not in seen["env"]


def test_mcp_marker_is_resolved_for_the_project(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    (tmp_path / ".claude.json").write_text('{"mcpServers": {"a": {"command": "x"}}}')
    cmd = build_command("sid", "hi", False, ["--ccc-mcp=a"], None, str(tmp_path))
    assert "--ccc-mcp=a" not in cmd and "--strict-mcp-config" in cmd
    path = cmd[cmd.index("--mcp-config") + 1]
    assert json.loads(open(path).read()) == {"mcpServers": {"a": {"command": "x"}}}


def test_a_prompt_too_long_for_an_argument_is_left_to_standard_input():
    """Linux refuses one argument over 128 KiB: the command then carries no prompt at all (`claude -p` reads it
    from its standard input)."""
    from ccc.runner import MAX_PROMPT_ARGUMENT_BYTES, prompt_on_stdin

    long = "ž" * (MAX_PROMPT_ARGUMENT_BYTES // 2 + 1)  # counted in bytes, not characters
    assert prompt_on_stdin(long) and not prompt_on_stdin("ž" * (MAX_PROMPT_ARGUMENT_BYTES // 2))
    cmd = build_command("sid", long, False, ["--model", "haiku"])
    assert cmd == ["claude", "--session-id", "sid", "-p", "--output-format", "json", "--model", "haiku"]
    assert all(len(arg.encode()) < 128 * 1024 for arg in cmd)


async def test_a_long_prompt_reaches_the_program_on_its_standard_input(tmp_path, monkeypatch):
    """Run for real, with a stand-in for claude that echoes what it was given: a prompt over the limit of one
    argument starts (no "Argument list too long") and arrives whole."""
    from ccc import runner

    fake = tmp_path / "bin" / "claude"
    fake.parent.mkdir()
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import hashlib, json, sys\n"
        "text = sys.stdin.read()\n"
        "print(json.dumps({'is_error': False, 'result': hashlib.sha256(text.encode()).hexdigest() + ' ' + sys.argv[-1]}))\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:/usr/bin:/bin")
    import hashlib

    prompt = "- item\n" + "x" * (200 * 1024)
    result = await runner.execute(str(tmp_path), "sid", prompt, False, [])
    assert result.result_text == hashlib.sha256(prompt.encode()).hexdigest() + " json", result.error_text
