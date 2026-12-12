"""The slash commands a conversation can use, as Claude Code names them (ccc_android#132)."""
from __future__ import annotations

import json
import subprocess

from ccc import slash_commands

REAL_FETCH = slash_commands.fetch  # the conftest stubs it in every test: here it is what is tested


def _answer(commands) -> dict:
    return {"type": "control_response",
            "response": {"subtype": "success", "request_id": "ccc-commands", "response": {"commands": commands}}}


def test_claude_codes_answer_names_each_command_with_what_goes_after_it():
    listed = slash_commands.parse(_answer([
        {"name": "model", "description": "Set the AI model for Claude Code", "argumentHint": "<model>", "builtin": True},
        {"name": "code-review", "description": "Review the current diff … (long)", "menuDescription": "Review the diff",
         "argumentHint": "[low|high] [<pr#>]", "aliases": ["review"]},
        {"name": "__remote-workflow", "description": "plumbing"},
        {"name": "agents", "description": "(removed) Ask Claude to create subagents"},
        {"name": "rm -rf /", "description": "not a name"},
        {"name": "myplugin:deploy", "description": "Deploy", "aliases": ["ship", 3]},
        {"name": "model", "description": "twice"},
    ]))
    assert listed == [
        slash_commands.SlashCommand("model", "Set the AI model for Claude Code", "<model>"),
        slash_commands.SlashCommand("code-review", "Review the diff", "[low|high] [<pr#>]", ("review",)),
        slash_commands.SlashCommand("myplugin:deploy", "Deploy", "", ("ship",)),
    ]


def test_an_answer_of_another_shape_is_none():
    assert slash_commands.parse({"type": "system", "subtype": "init", "slash_commands": ["model"]}) is None
    assert slash_commands.parse({"type": "control_response", "response": {"response": {"commands": "model"}}}) is None
    assert slash_commands.parse(None) is None


def test_claude_code_is_asked_in_the_folder_without_a_message_or_hooks(tmp_path, monkeypatch):
    seen = {}

    def run(argv, **kwargs):
        seen.update(argv=argv, **kwargs)
        out = json.dumps({"type": "system", "subtype": "hook_started"}) + "\n" + json.dumps(_answer([{"name": "context"}]))
        return subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(subprocess, "run", run)
    assert REAL_FETCH(str(tmp_path)) == [slash_commands.SlashCommand("context")]
    assert seen["cwd"] == str(tmp_path)
    assert "--no-session-persistence" in seen["argv"] and '{"disableAllHooks": true}' in seen["argv"]
    assert json.loads(seen["input"])["request"] == {"subtype": "initialize"}  # the only thing sent
    assert REAL_FETCH(str(tmp_path / "gone")) is None


def test_the_answer_is_kept_for_each_folder_and_without_one_the_few_are_offered(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(slash_commands, "fetch",
                        lambda folder, account=None: asked.append(folder) or [slash_commands.SlashCommand("btw")])
    assert slash_commands.commands(str(tmp_path)) == ([slash_commands.SlashCommand("btw")], True)
    assert slash_commands.commands(str(tmp_path)) == ([slash_commands.SlashCommand("btw")], True)
    assert asked == [str(tmp_path)]  # the second time from what was kept

    monkeypatch.setattr(slash_commands, "fetch", lambda folder, account=None: None)
    assert slash_commands.commands(str(tmp_path / "other")) == (list(slash_commands.FALLBACK), False)


def test_a_message_typed_into_the_terminal_has_the_terminals_commands_too(tmp_path, monkeypatch):
    """Claude Code lists only what `claude -p` runs; an interactive one has /btw as well (ccc_android#132)."""
    monkeypatch.setattr(slash_commands, "fetch", lambda folder, account=None: [
        slash_commands.SlashCommand("context"), slash_commands.SlashCommand("helper", aliases=("help",))])
    headless, _named = slash_commands.commands(str(tmp_path))
    assert [c.name for c in headless] == ["context", "helper"]
    terminal, _named = slash_commands.commands(str(tmp_path), terminal=True)
    names = [c.name for c in terminal]
    assert names[:2] == ["context", "helper"] and "btw" in names
    assert "help" not in names  # Claude Code's own name for it wins
    assert next(c for c in terminal if c.name == "btw").argument_hint == "<question>"
