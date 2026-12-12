import os

import pytest

# Tests run in English whatever the machine's locale or ccc setting (see ccc.i18n).
os.environ["CCC_LANG"] = "en"



@pytest.fixture(autouse=True)
def _running_ccc_has_no_version(monkeypatch):
    # updates.running_version() of a checkout is its newest tag: the tests must not depend on which tags the
    # developer's checkout has. "No version" keeps every update a test saves (ccc.updates.load, #348).
    monkeypatch.setattr("ccc.updates.running_version", lambda: "0.0.0-dev")


@pytest.fixture(autouse=True)
def _not_in_the_developers_checkout(monkeypatch):
    """ccc looks at the checkout it runs from (updates: its branch, uncommitted changes, a fetch to update) — in the
    tests that is the developer's own repository. No test may run git there: a git killed at its timeout left its
    .git/index.lock behind, and the developer's next commit failed. A test that wants a checkout makes its own."""
    from pathlib import Path

    from ccc import updates
    from ccc.instance import PROJECT_DIR

    real = updates._git
    own = PROJECT_DIR.resolve()

    def guarded(repo, *args, **kwargs):
        if Path(repo).resolve() == own:
            raise OSError("no git in the developer's checkout from a test")
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(updates, "_git", guarded)


@pytest.fixture(autouse=True)
def _no_live_usage_api(monkeypatch):
    # The daemon reads the account's usage (a live HTTPS request) before
    # starting items and after rate limits. Tests must never hit the
    # network: default to "usage unknown"; tests that need figures patch it.
    monkeypatch.setattr("ccc.orchestrator.get_pro_usage", lambda force_refresh=False, profile="": None)


@pytest.fixture(autouse=True)
def _no_real_tmux(monkeypatch):
    # Interactive conversations start a real `claude` in tmux (and paste
    # prompts into it) — a test that reached that code once sent a real
    # prompt. Every test fakes managed_sessions / cli_pane at the level it
    # needs; reaching the real tmux fails loudly instead.
    def refuse(args, input_text=None):
        raise RuntimeError(f"test tried to run real tmux: {args}")

    monkeypatch.setattr("ccc.managed_sessions._run", refuse)
    # Tests may run inside tmux: never split the developer's own window.
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)


@pytest.fixture(autouse=True)
def _images_dir(tmp_path_factory, monkeypatch):
    """The images sent in conversations (ccc.images) in a folder of the test's own — none until one is sent."""
    monkeypatch.setenv("CCC_IMAGES_DIR", str(tmp_path_factory.mktemp("ccc-images") / "images"))


@pytest.fixture(autouse=True)
def _models(tmp_path_factory, monkeypatch):
    """Anthropic's list of models (ccc.model_catalog): never asked from a test, kept in a folder of the test's own.
    Without a list the families are offered, as before one was ever read."""
    from ccc import model_catalog

    monkeypatch.setattr(model_catalog, "CACHE_PATH", tmp_path_factory.mktemp("ccc-models") / "models_cache.json")
    monkeypatch.setattr(model_catalog, "fetch", lambda: None)


@pytest.fixture(autouse=True)
def _slash_commands(tmp_path_factory, monkeypatch):
    """Claude Code's slash commands (ccc.slash_commands): never asked from a test — no claude runs —, kept in a
    folder of the test's own. Without an answer the few of FALLBACK are offered."""
    from ccc import slash_commands

    monkeypatch.setattr(slash_commands, "CACHE_PATH", tmp_path_factory.mktemp("ccc-slash") / "slash_commands_cache.json")
    monkeypatch.setattr(slash_commands, "fetch", lambda folder, account=None: None)


@pytest.fixture(autouse=True)
def tmux_dir(tmp_path_factory, monkeypatch):
    """ccc's tmux sockets (ccc.tmux) in a directory of the test's own, and
    no servers from before #280: the real ones on this machine must not
    decide which socket a test sees."""
    path = tmp_path_factory.mktemp("ccc-tmux")
    monkeypatch.setenv("CCC_TMUX_DIR", str(path))
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path_factory.mktemp("tmux-tmpdir")))
    monkeypatch.delenv("CCC_TMUX_BIN", raising=False)
    return str(path)


@pytest.fixture(autouse=True)
def _flat_conversation_list(monkeypatch):
    # The list groups conversations by project by default (ccc.groups): each
    # test's tmp folder would get a heading of its own. Tests of other
    # features see the flat list; tests/test_groups.py turns grouping on.
    monkeypatch.setattr("ccc.groups.mode", lambda storage: "own")


@pytest.fixture(autouse=True)
def _ccc_colours(monkeypatch):
    # ccc's views use its $ccc-… colours (ccc.tui.theme), which CCContinueApp
    # hands to Textual; the small host apps of the tests stand in for it.
    from textual.app import App

    from ccc.tui import theme

    monkeypatch.setattr(App, "get_theme_variable_defaults", lambda self: theme.VARIABLES)


@pytest.fixture(autouse=True)
def _no_real_claude_config(tmp_path_factory, monkeypatch):
    # The New conversation window lists the MCP servers of ~/.claude.json
    # (ccc.mcp_servers): tests must neither read the developer's real ones
    # nor depend on them.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path_factory.mktemp("claude-config")))
    monkeypatch.setenv("CCC_MCP_DIR", str(tmp_path_factory.mktemp("ccc-mcp")))
    # Nor the developer's own Claude accounts (ccc.profiles).
    monkeypatch.setenv("CCC_PROFILES_FILE", str(tmp_path_factory.mktemp("ccc-profiles") / "profiles.json"))


@pytest.fixture(autouse=True)
def _no_real_state_dir(tmp_path_factory, monkeypatch):
    # The shell tiles' saved screens (ccc.tile_resume) live under XDG_STATE_HOME: a test must never write or
    # delete the developer's own.
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("xdg-state")))
    # …nor what Claude Code's hooks said about a tile (ccc.tile_hooks, in the runtime folder).
    from ccc import tile_hooks

    hooks = tmp_path_factory.mktemp("tile-hooks")
    monkeypatch.setattr(tile_hooks, "state_dir", lambda: hooks)


@pytest.fixture(autouse=True)
def _caller_is_a_person(monkeypatch):
    # `ccc conversation` / `ccc tile` tell an agent by a Claude Code above the process (ccc.agent_calls): the
    # tests may themselves run under Claude Code, and must not get an agent's limits for it.
    from ccc import agent_calls

    monkeypatch.setattr(agent_calls, "find", lambda storage: agent_calls.PERSON)
