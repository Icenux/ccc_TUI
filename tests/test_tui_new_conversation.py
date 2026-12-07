import json

import pytest
from textual.app import App
from textual.widgets import Button, Checkbox, Input, OptionList

from ccc.storage import Storage
from ccc.tui.new_conversation import NewConversationModal


async def _settle(app, pilot):
    """Let the dialog's own workers (the folder being read, suggestions, project search, Start) finish and their
    results arrive."""
    import asyncio
    await pilot.pause()
    for _i in range(250):
        if not [w for w in app.workers if w.group in ("folder", "suggest", "project-search", "start")
                and not w.is_finished]:
            break
        await asyncio.sleep(0.02)
    await pilot.pause()
    await pilot.pause()


def _host(modal, results):
    class Host(App):
        async def on_mount(self):
            await self.push_screen(modal, results.append)
    return Host()


@pytest.mark.asyncio
async def test_start_creates_queue_with_ticked_flags(tmp_path):
    storage = Storage(tmp_path / "h.db")
    project = tmp_path / "proj"; project.mkdir()
    results = []
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        app.screen.query_one("#launch-path", Input).value = str(project)
        app.screen.query_one("#opt-model_haiku", Checkbox).value = True
        await _settle(app, pilot)
        await pilot.click("#launch-start")
        await _settle(app, pilot)
    queue = storage.get_queue(results[0])
    assert queue.project_path == str(project)
    assert queue.launch_flags == ["--dangerously-skip-permissions", "--model", "haiku"]


@pytest.mark.asyncio
async def test_exclusive_checkboxes_untick_each_other(tmp_path):
    app = _host(NewConversationModal(Storage(tmp_path / "h.db"), browse_root=tmp_path), [])
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        app.screen.query_one("#opt-model_opus", Checkbox).value = True
        await _settle(app, pilot)
        app.screen.query_one("#opt-model_sonnet", Checkbox).value = True
        await _settle(app, pilot)
        assert app.screen.query_one("#opt-model_opus", Checkbox).value is False
        assert app.screen.query_one("#opt-fork", Checkbox).disabled


@pytest.mark.asyncio
async def test_bad_path_shows_error_and_creates_nothing(tmp_path):
    storage = Storage(tmp_path / "h.db")
    results = []
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        app.screen.query_one("#launch-path", Input).value = str(tmp_path / "missing")
        await pilot.click("#launch-start")
        await _settle(app, pilot)
        assert "not an existing directory" in str(app.screen.query_one("#launch-error").render())
    assert results == [] and storage.list_queues() == []


@pytest.mark.asyncio
async def test_recent_directory_fills_path(tmp_path):
    storage = Storage(tmp_path / "h.db")
    storage.create_queue("a", str(tmp_path), "s1")
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        recent = app.screen.query_one("#recent-dirs", OptionList)
        recent.highlighted = 0
        recent.action_select()
        await _settle(app, pilot)
        assert app.screen.query_one("#launch-path", Input).value == str(tmp_path)


@pytest.mark.asyncio
async def test_resume_lists_sessions_of_path(tmp_path, monkeypatch):
    from datetime import datetime
    from ccc.transcript import SessionSummary
    monkeypatch.setattr("ccc.tui.new_conversation.list_sessions_for_directory",
                        lambda p, profile="": [SessionSummary("sid-1", datetime(2026, 10, 1, 9, 0), "fix the bug", 4)])
    # Resuming works only for a session recorded in that folder (#160).
    monkeypatch.setattr("ccc.orchestrator.list_sessions_for_directory",
                        lambda p: [SessionSummary("sid-1", datetime(2026, 10, 1, 9, 0), "fix the bug", 4)])
    monkeypatch.setattr("ccc.orchestrator.session_recorded_in", lambda session_id, path: True)
    storage = Storage(tmp_path / "h.db")
    results = []
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        app.screen.query_one("#launch-path", Input).value = str(tmp_path)
        app.screen.query_one("#opt-session_resume", Checkbox).value = True
        await _settle(app, pilot)
        sessions = app.screen.query_one("#resume-sessions", OptionList)
        assert sessions.display and sessions.option_count == 1
        sessions.highlighted = 0
        await pilot.click("#launch-start")
        await _settle(app, pilot)
    assert storage.get_queue(results[0]).session_id == "sid-1"


@pytest.mark.asyncio
async def test_auto_continue_checkbox(tmp_path):
    storage = Storage(tmp_path / "h.db")
    results = []
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        box = app.screen.query_one("#auto-continue", Checkbox)
        assert box.value is True
        box.value = False
        app.screen.query_one("#launch-path", Input).value = str(tmp_path)
        await _settle(app, pilot)
        await pilot.click("#launch-start")
        await _settle(app, pilot)
    assert storage.get_queue(results[0]).auto_continue is False


@pytest.mark.asyncio
async def test_remote_control_checkbox_default_on(tmp_path):
    from ccc.models import DeliveryMode

    storage = Storage(tmp_path / "h.db")
    results = []
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        assert app.screen.query_one("#remote-control", Checkbox).value is True
        app.screen.query_one("#launch-path", Input).value = str(tmp_path)
        await pilot.click("#launch-start")
        await _settle(app, pilot)
    assert storage.get_queue(results[0]).delivery_mode == DeliveryMode.REMOTE_CONTROL


@pytest.mark.asyncio
async def test_remote_control_unticked_gives_interactive_cli(tmp_path):
    # Every new conversation is the real Claude Code CLI (issue #12).
    from ccc.models import DeliveryMode

    storage = Storage(tmp_path / "h.db")
    results = []
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        app.screen.query_one("#remote-control", Checkbox).value = False
        app.screen.query_one("#launch-path", Input).value = str(tmp_path)
        await _settle(app, pilot)
        await pilot.click("#launch-start")
        await _settle(app, pilot)
    assert storage.get_queue(results[0]).delivery_mode == DeliveryMode.INTERACTIVE


@pytest.mark.asyncio
async def test_dialog_prefills_last_choice_and_saves_it(tmp_path):
    from ccc.presets import LaunchChoice, load_last, save_last
    from ccc.launch_options import DEFAULT_SELECTION, toggle

    storage = Storage(tmp_path / "h.db")
    save_last(storage, LaunchChoice(toggle(DEFAULT_SELECTION, "model_opus", True), auto_continue=False, remote_control=False))
    results = []
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        assert app.screen.query_one("#opt-model_opus", Checkbox).value is True
        assert app.screen.query_one("#auto-continue", Checkbox).value is False
        assert app.screen.query_one("#remote-control", Checkbox).value is False
        app.screen.query_one("#opt-effort_max", Checkbox).value = True
        app.screen.query_one("#launch-path", Input).value = str(tmp_path)
        await _settle(app, pilot)
        await pilot.click("#launch-start")
        await _settle(app, pilot)
    last = load_last(storage)
    assert {"model_opus", "effort_max"} <= last.selection


@pytest.mark.asyncio
async def test_preset_select_applies_and_save_as_preset(tmp_path):
    from textual.widgets import Select
    from ccc.presets import LaunchChoice, list_presets, save_preset
    from ccc.launch_options import DEFAULT_SELECTION, toggle

    storage = Storage(tmp_path / "h.db")
    save_preset(storage, "haiku-fast", LaunchChoice(toggle(DEFAULT_SELECTION, "model_haiku", True), True, False))
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        app.screen.query_one("#preset-select", Select).value = "haiku-fast"
        await _settle(app, pilot)
        assert app.screen.query_one("#opt-model_haiku", Checkbox).value is True
        assert app.screen.query_one("#remote-control", Checkbox).value is False
        app.screen.query_one("#opt-effort_xhigh", Checkbox).value = True
        await _settle(app, pilot)
        await pilot.click("#preset-save")
        await _settle(app, pilot)
        app.screen.query_one("#preset-name", Input).value = "haiku-xhigh"
        await pilot.press("enter")
        await _settle(app, pilot)
        assert isinstance(app.screen, NewConversationModal)
    presets = list_presets(storage)
    assert "effort_xhigh" in presets["haiku-xhigh"].selection


@pytest.mark.asyncio
async def test_clicked_option_stays_readable(tmp_path):
    # Textual's ToggleButton:focus adds a tall border; on the dialog's
    # 1-row checkboxes it covered the row — a grey box, label gone.
    storage = Storage(tmp_path / "h.db")
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        await _settle(app, pilot)  # every option is shown (#337)
        app.screen.query_one("#opt-model_sonnet").scroll_visible(animate=False)
        await _settle(app, pilot)
        await pilot.click("#opt-model_sonnet")
        await _settle(app, pilot)
        box = app.screen.query_one("#opt-model_sonnet", Checkbox)
        assert box.has_focus and box.value
        assert box.styles.border_top[0] in ("", "none")
        assert box.content_region.height == 1


@pytest.mark.asyncio
async def test_clearing_the_preset_select_keeps_the_options(tmp_path, monkeypatch):
    # The empty choice is Select.NULL (Select.BLANK is just False in Textual 8):
    # clearing the select must return early, not look the value up as a preset.
    from textual.widgets import Select
    from ccc import presets
    from ccc.presets import LaunchChoice, save_preset
    from ccc.launch_options import DEFAULT_SELECTION, toggle

    storage = Storage(tmp_path / "h.db")
    save_preset(storage, "haiku-fast", LaunchChoice(toggle(DEFAULT_SELECTION, "model_haiku", True), True, False))
    looked_up = []

    class Recording(dict):
        def get(self, key, default=None):
            looked_up.append(key)
            return super().get(key, default)

    monkeypatch.setattr("ccc.tui.new_conversation.list_presets", lambda s: Recording(presets.list_presets(s)))
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        select = app.screen.query_one("#preset-select", Select)
        select.value = "haiku-fast"
        await _settle(app, pilot)
        select.clear()
        await _settle(app, pilot)
        assert select.value is Select.NULL
        assert looked_up == ["haiku-fast"]
        assert app.screen.query_one("#opt-model_haiku", Checkbox).value is True  # kept


def _claude_config(monkeypatch, tmp_path, servers):
    config = tmp_path / "claude-config"
    config.mkdir(exist_ok=True)
    (config / ".claude.json").write_text(json.dumps({"mcpServers": servers}))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))


@pytest.mark.asyncio
async def test_mcp_servers_of_the_folder_can_be_picked(tmp_path, monkeypatch):
    storage = Storage(tmp_path / "h.db")
    project = tmp_path / "proj"; project.mkdir()
    _claude_config(monkeypatch, tmp_path, {"db": {"command": "x"}, "docs": {"command": "y"}})
    results = []
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        assert not app.screen.query_one("#mcp-servers").display  # hidden until the mode is ticked
        app.screen.query_one("#launch-path", Input).value = str(project)
        app.screen.query_one("#opt-mcp_select", Checkbox).value = True
        await _settle(app, pilot)
        boxes = {c.mcp_name: c for c in app.screen.query("#mcp-servers Checkbox")}
        assert sorted(boxes) == ["db", "docs"] and not any(c.value for c in boxes.values())
        boxes["docs"].value = True
        await _settle(app, pilot)
        await pilot.click("#launch-start")
        await _settle(app, pilot)
    assert storage.get_queue(results[0]).launch_flags == ["--dangerously-skip-permissions", "--ccc-mcp=docs"]


@pytest.mark.asyncio
async def test_ticking_a_server_turns_the_mode_on_and_unticking_the_mode_clears_them(tmp_path, monkeypatch):
    storage = Storage(tmp_path / "h.db")
    project = tmp_path / "proj"; project.mkdir()
    _claude_config(monkeypatch, tmp_path, {"db": {"command": "x"}})
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        app.screen.query_one("#launch-path", Input).value = str(project)
        app.screen.query_one("#opt-mcp_select", Checkbox).value = True
        await _settle(app, pilot)
        server = app.screen.query_one("#mcp-servers Checkbox", Checkbox)
        server.value = True
        await _settle(app, pilot)
        assert "mcp:db" in app.screen.selection
        app.screen.query_one("#opt-mcp_select", Checkbox).value = False
        await _settle(app, pilot)
        assert not any(k.startswith("mcp") for k in app.screen.selection)
        assert not app.screen.query_one("#mcp-servers").display


@pytest.mark.asyncio
async def test_plugins_start_ticked_as_enabled_and_can_be_unticked(tmp_path, monkeypatch):
    import json
    storage = Storage(tmp_path / "h.db")
    project = tmp_path / "proj"; project.mkdir()
    cfg = tmp_path / "claude"; (cfg / "plugins").mkdir(parents=True)
    (cfg / "plugins" / "installed_plugins.json").write_text(json.dumps({"plugins": {"a@m": [{}], "b@m": [{}]}}))
    (cfg / "settings.json").write_text(json.dumps({"enabledPlugins": {"a@m": True, "b@m": True}}))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    results = []
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        assert not app.screen.query_one("#plugin-list").display
        app.screen.query_one("#launch-path", Input).value = str(project)
        app.screen.query_one("#opt-plugins_select", Checkbox).value = True
        await _settle(app, pilot)
        boxes = {c.plugin_id: c for c in app.screen.query("#plugin-list Checkbox")}
        assert sorted(boxes) == ["a@m", "b@m"] and all(c.value for c in boxes.values())
        boxes["b@m"].value = False
        await _settle(app, pilot)
        await pilot.click("#launch-start")
        await _settle(app, pilot)
    assert storage.get_queue(results[0]).launch_flags == ["--dangerously-skip-permissions", "--ccc-plugins=a@m"]




# --- #337: the design A ---------------------------------------------------

from ccc import folder_browse as fb  # noqa: E402
from ccc.presets import LaunchChoice, default_preset_name, save_preset, set_default_preset  # noqa: E402
from ccc.tui.new_conversation import ProjectSearchModal, _FolderTree  # noqa: E402


@pytest.mark.asyncio
async def test_layout_follows_the_design(tmp_path):
    # name and preset on top, then the folder; the recent ones beside the tree; every option shown.
    work = tmp_path / "work"; work.mkdir()
    storage = Storage(tmp_path / "h.db")
    storage.create_queue("a", str(work), "s1")
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 70)) as pilot:
        await _settle(app, pilot)
        dialog = app.screen
        path_y = dialog.query_one("#launch-path").region.y
        assert dialog.query_one("#launch-name").region.y < path_y
        assert dialog.query_one("#preset-select").region.y < path_y
        assert dialog.query_one("#nc-recent-box").region.x < dialog.query_one("#nc-browse").region.x
        assert dialog.query_one("#nc-recent-box").region.y == dialog.query_one("#nc-browse").region.y
        assert "session" in str(dialog.query_one("#nc-session-hint").render()).lower()
        for key in ("opt-session_new", "opt-perm_skip", "opt-model_opus", "opt-effort_high", "opt-mcp_select", "opt-other_chrome"):
            assert dialog.query_one(f"#{key}").display


@pytest.mark.asyncio
async def test_recent_box_is_hidden_when_empty_and_skips_missing_folders(tmp_path):
    storage = Storage(tmp_path / "h.db")
    storage.create_queue("gone", str(tmp_path / "deleted"), "s1")
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 60)) as pilot:
        await _settle(app, pilot)
        assert not app.screen.query_one("#nc-recent-box").display
    storage.create_queue("here", str(tmp_path), "s2")
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 60)) as pilot:
        await _settle(app, pilot)
        recent = app.screen.query_one("#recent-dirs", OptionList)
        assert [recent.get_option_at_index(i).id for i in range(recent.option_count)] == [str(tmp_path)]


@pytest.mark.asyncio
async def test_tab_completes_the_path_and_enter_only_moves_on(tmp_path):
    (tmp_path / "project-a").mkdir(); (tmp_path / "project-b").mkdir(); (tmp_path / "other").mkdir()
    results = []
    storage = Storage(tmp_path / "h.db")
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async with app.run_test(size=(160, 70)) as pilot:
        await _settle(app, pilot)
        field = app.screen.query_one("#launch-path", Input)
        field.value = str(tmp_path) + "/pro"
        await _settle(app, pilot)
        assert "project-a/" in str(app.screen.query_one("#nc-complete").render())  # the choices under the field
        await pilot.press("tab")
        assert field.value == str(tmp_path) + "/project-"  # what the choices share
        field.value = str(tmp_path) + "/oth"
        await pilot.press("tab")
        assert field.value == str(tmp_path) + "/other/"
        await pilot.press("enter")  # confirms the folder, doesn't start
        await _settle(app, pilot)
        assert results == [] and app.screen.focused is not field
        await pilot.press("tab")  # nothing to complete in an empty field... moves on
        app.screen.query_one("#launch-start").press()
        await _settle(app, pilot)
        assert len(results) == 1


@pytest.mark.asyncio
async def test_typed_folder_opens_in_the_tree_and_left_goes_up(tmp_path):
    (tmp_path / "work" / "inner").mkdir(parents=True)
    storage = Storage(tmp_path / "h.db")
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 70)) as pilot:
        await _settle(app, pilot)
        dialog = app.screen
        dialog.query_one("#launch-path", Input).value = str(tmp_path / "work") + "/"
        await _settle(app, pilot)
        tree = dialog.query_one("#dir-tree", _FolderTree)
        assert str(tree.path) == str(tmp_path / "work")
        assert str(tmp_path.name) in str(dialog.query_one("#nc-crumb").render()) or "work" in str(dialog.query_one("#nc-crumb").render())
        dialog.browse_up()
        assert str(tree.path) == str(tmp_path)


def test_tree_leaves_out_hidden_and_system_folders(tmp_path):
    for name in (".git", ".cache", "shown"):
        (tmp_path / name).mkdir()
    (tmp_path / "file.txt").write_text("x")
    tree = _FolderTree(str(tmp_path))
    kept = [p.name for p in tree.filter_paths(sorted(tmp_path.iterdir()))]
    assert kept == ["shown"]
    from pathlib import Path
    assert [p.name for p in tree.filter_paths([Path("/proc"), Path("/mnt")])] == ["mnt"]


@pytest.mark.asyncio
async def test_options_that_make_no_sense_are_off_with_a_reason(tmp_path, monkeypatch):
    import ccc.tui.new_conversation as nc
    plain = tmp_path / "plain"; plain.mkdir()
    repo = tmp_path / "repo"; (repo / ".git").mkdir(parents=True)

    class Found:
        session_id = "s1"; message_count = 3; first_prompt = "hi"
        from datetime import datetime
        modified = datetime(2026, 1, 1)

    monkeypatch.setattr(nc, "list_sessions_for_directory",
                        lambda path, profile="": [Found()] if path == str(repo) else [])
    storage = Storage(tmp_path / "h.db")
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 70)) as pilot:
        await _settle(app, pilot)
        dialog = app.screen
        field = dialog.query_one("#launch-path", Input)
        field.value = str(plain)
        await _settle(app, pilot)
        assert dialog.query_one("#opt-session_continue", Checkbox).disabled
        assert "žádný" in str(dialog.query_one("#desc-session_continue").render()) or "no earlier" in str(dialog.query_one("#desc-session_continue").render())
        assert dialog.query_one("#own-worktree", Checkbox).disabled and dialog.query_one("#opt-fork", Checkbox).disabled
        field.value = str(repo)
        await _settle(app, pilot)
        assert not dialog.query_one("#opt-session_continue", Checkbox).disabled
        assert not dialog.query_one("#opt-session_resume", Checkbox).disabled
        assert not dialog.query_one("#own-worktree", Checkbox).disabled
        dialog.query_one("#opt-session_continue", Checkbox).value = True
        await _settle(app, pilot)
        assert "session_continue" in dialog.selection and not dialog.query_one("#opt-fork", Checkbox).disabled
        field.value = str(plain)  # the folder changes: nothing to continue → a new session
        await _settle(app, pilot)
        assert "session_new" in dialog.selection and "session_continue" not in dialog.selection


@pytest.mark.asyncio
async def test_default_preset_opens_the_window_and_star_sets_it(tmp_path):
    storage = Storage(tmp_path / "h.db")
    save_preset(storage, "deep", LaunchChoice(frozenset({"session_new", "perm_plan", "model_opus"}), False, False))
    save_preset(storage, "quick", LaunchChoice(frozenset({"session_new", "perm_skip", "model_haiku"}), True, True))
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 70)) as pilot:
        await _settle(app, pilot)
        dialog = app.screen
        assert "perm_plan" not in dialog.selection and default_preset_name(storage) is None  # none set: as before
        dialog.query_one("#preset-select").value = "deep"
        await _settle(app, pilot)
        assert "perm_plan" in dialog.selection
        dialog.query_one("#preset-default", Button).press()
        await _settle(app, pilot)
        assert default_preset_name(storage) == "deep"
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 70)) as pilot:
        await _settle(app, pilot)
        dialog = app.screen
        assert {"perm_plan", "model_opus"} <= dialog.selection  # it opens with the default preset
        assert not dialog.query_one("#auto-continue", Checkbox).value
        assert dialog.query_one("#preset-select").value == "deep"
        dialog.query_one("#preset-default", Button).press()  # again: no default
        await _settle(app, pilot)
        assert default_preset_name(storage) is None


@pytest.mark.asyncio
async def test_star_needs_a_preset(tmp_path):
    storage = Storage(tmp_path / "h.db")
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 70)) as pilot:
        await _settle(app, pilot)
        app.screen.query_one("#preset-default", Button).press()
        await _settle(app, pilot)
        assert "preset" in str(app.screen.query_one("#launch-error").render()).lower() or "předvolbu" in str(app.screen.query_one("#launch-error").render())
        assert default_preset_name(storage) is None


@pytest.mark.asyncio
async def test_narrow_window_stacks_the_columns(tmp_path):
    storage = Storage(tmp_path / "h.db")
    storage.create_queue("a", str(tmp_path), "s1")
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(80, 60)) as pilot:
        await _settle(app, pilot)
        dialog = app.screen
        assert dialog.has_class("-narrow")
        assert dialog.query_one("#nc-recent-box").region.y < dialog.query_one("#nc-browse").region.y
        assert dialog.query_one("#launch-start").display


@pytest.mark.asyncio
async def test_find_project_searches_on_request_and_fills_the_folder(tmp_path):
    (tmp_path / "disk" / "shop-api" / ".git").mkdir(parents=True)
    (tmp_path / "disk" / "blog" / ".git").mkdir(parents=True)
    storage = Storage(tmp_path / "h.db")
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 70)) as pilot:
        await _settle(app, pilot)
        dialog = app.screen
        app.push_screen(ProjectSearchModal(roots=[str(tmp_path)]), dialog._found_project)
        await _settle(app, pilot)
        search = app.screen
        assert isinstance(search, ProjectSearchModal)
        search.query_one("#ps-query", Input).value = "shop"
        await _settle(app, pilot)
        results = search.query_one("#ps-results", OptionList)
        assert [results.get_option_at_index(i).id for i in range(results.option_count)] == [str(tmp_path / "disk" / "shop-api")]
        await pilot.press("enter")
        await _settle(app, pilot)
        assert app.screen is dialog and dialog.query_one("#launch-path", Input).value == str(tmp_path / "disk" / "shop-api")


@pytest.mark.asyncio
async def test_the_default_account_is_preselected_and_star_sets_it(tmp_path, monkeypatch):
    from textual.widgets import Select

    from ccc import profiles
    monkeypatch.setenv("HOME", str(tmp_path))
    profiles.add("work", str(tmp_path / "claude-work"))
    profiles.add("home", str(tmp_path / "claude-home"))
    profiles.set_default("work")
    storage = Storage(tmp_path / "h.db")
    project = tmp_path / "proj"; project.mkdir()
    results = []
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async with app.run_test(size=(160, 60)) as pilot:
        await _settle(app, pilot)
        select = app.screen.query_one("#profile-select", Select)
        assert select.value == "work"
        select.value = "home"
        await _settle(app, pilot)
        app.screen.query_one("#profile-default", Button).press()
        await _settle(app, pilot)
        assert profiles.default_name() == "home" and select.value == "home"
        app.screen.query_one("#profile-default", Button).press()  # again: no default
        await _settle(app, pilot)
        assert profiles.default_name() == ""
        select.value = "work"
        app.screen.query_one("#launch-path", Input).value = str(project)
        await _settle(app, pilot)
        app.screen.query_one("#launch-start", Button).press()
        await _settle(app, pilot)
    assert storage.get_queue(results[0]).profile == "work"


@pytest.mark.asyncio
async def test_without_accounts_the_dialog_has_no_account_choice(tmp_path):
    storage = Storage(tmp_path / "h.db")
    app = _host(NewConversationModal(storage, browse_root=tmp_path), [])
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        assert not app.screen.query("#profile-select")


# --- the folder is read in a worker; the tree opens next to the last project ---


def test_tree_opens_next_to_the_last_used_project_else_at_home(tmp_path, monkeypatch):
    from ccc.tui.new_conversation import default_browse_root

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    storage = Storage(tmp_path / "h.db")
    assert default_browse_root(storage) == tmp_path / "home"  # nothing used yet
    project = tmp_path / "projekty" / "proj"
    project.mkdir(parents=True)
    storage.create_queue("a", str(project), "s1")
    assert default_browse_root(storage) == tmp_path / "projekty"
    # A conversation in a worktree of ccc's own (a hidden folder) doesn't move the tree there.
    worktree = project / ".claude" / "worktrees" / "w"
    worktree.mkdir(parents=True)
    storage.create_queue("b", str(worktree), "s2")
    assert default_browse_root(storage) == tmp_path / "projekty"


@pytest.mark.asyncio
async def test_folder_is_read_off_the_ui_thread_and_a_late_answer_is_dropped(tmp_path, monkeypatch):
    import threading

    import ccc.tui.new_conversation as nc

    slow = tmp_path / "slow"; slow.mkdir()
    fast = tmp_path / "fast"; (fast / ".git").mkdir(parents=True)
    release = threading.Event()
    threads = []

    def sessions(path, profile=""):
        threads.append(threading.current_thread())
        if path == str(slow):
            release.wait(5)
        return []

    monkeypatch.setattr(nc, "list_sessions_for_directory", sessions)
    app = _host(NewConversationModal(Storage(tmp_path / "h.db"), browse_root=tmp_path), [])
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        dialog = app.screen
        field = dialog.query_one("#launch-path", Input)
        field.value = str(slow)
        await pilot.pause()  # the window goes on while the folder is being read
        field.value = str(fast)
        await pilot.pause()
        release.set()
        await _settle(app, pilot)
        assert threads and threading.main_thread() not in threads
        # What is shown belongs to the folder chosen last, not to the answer that came last.
        assert dialog._facts_for == (str(fast), "") and not dialog.query_one("#own-worktree", Checkbox).disabled


@pytest.mark.asyncio
async def test_start_pressed_before_the_folder_was_read_waits_for_it(tmp_path, monkeypatch):
    import threading

    import ccc.tui.new_conversation as nc

    project = tmp_path / "proj"; project.mkdir()
    release = threading.Event()

    def sessions(path, profile=""):
        if path == str(project):
            release.wait(5)
        return []

    monkeypatch.setattr(nc, "list_sessions_for_directory", sessions)
    storage = Storage(tmp_path / "h.db")
    results = []
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        app.screen.query_one("#launch-path", Input).value = str(project)
        await pilot.pause()
        app.screen.query_one("#launch-start", Button).press()
        await pilot.pause()
        assert results == [] and storage.list_queues() == []
        release.set()
        await _settle(app, pilot)
    assert storage.get_queue(results[0]).project_path == str(project)


@pytest.mark.asyncio
async def test_mcp_servers_plugins_and_agents_are_those_of_the_chosen_account(tmp_path, monkeypatch):
    """Each account has its own Claude Code folder: the window lists what the account the conversation
    will run under has, not what the account ccc was started with has (#375) — and switching the account
    lists the other one's."""
    from textual.widgets import Select

    from ccc import profiles

    storage = Storage(tmp_path / "h.db")
    project = tmp_path / "proj"; project.mkdir()
    _claude_config(monkeypatch, tmp_path, {"old-only": {"command": "x"}})
    started = tmp_path / "claude-config"
    (started / "plugins").mkdir()
    (started / "plugins" / "installed_plugins.json").write_text(json.dumps({"plugins": {"old@m": [{}]}}))
    work = tmp_path / "claude-work"
    profiles.add("work", str(work))
    profiles.set_default("work")
    (work / ".claude.json").write_text(json.dumps({"mcpServers": {"new-only": {"command": "y"}}}))
    (work / "plugins").mkdir()
    (work / "plugins" / "installed_plugins.json").write_text(json.dumps({"plugins": {"new@m": [{}]}}))
    (work / "agents").mkdir()
    (work / "agents" / "helper.md").write_text("---\nname: helper\ndescription: helps\n---\nHelp.\n")
    results = []
    app = _host(NewConversationModal(storage, browse_root=tmp_path), results)
    async def listed(selector, attr, wanted):
        """What the list shows once it has been rebuilt (its checkboxes are mounted asynchronously)."""
        import asyncio
        for _i in range(150):
            await pilot.pause()
            boxes = list(app.screen.query(f"{selector} Checkbox"))
            found = sorted(getattr(c, attr) for c in boxes)
            # One rebuild's checkboxes only: those of the one before may still be on their way out.
            if found == sorted(wanted) and len({c.id.rsplit("-", 1)[0] for c in boxes}) <= 1:
                break
            await asyncio.sleep(0.02)
        return found

    async with app.run_test(size=(160, 50)) as pilot:
        await _settle(app, pilot)
        app.screen.query_one("#launch-path", Input).value = str(project)
        for option in ("mcp_select", "plugins_select", "agent_select"):  # one at a time, as clicked
            app.screen.query_one(f"#opt-{option}", Checkbox).value = True
            await _settle(app, pilot)
        assert await listed("#mcp-servers", "mcp_name", ["new-only"]) == ["new-only"]
        assert await listed("#plugin-list", "plugin_id", ["new@m"]) == ["new@m"]
        assert await listed("#agent-list", "agent_name", ["helper"]) == ["helper"]
        app.screen.query_one("#mcp-servers Checkbox", Checkbox).value = True
        await _settle(app, pilot)
        assert "mcp:new-only" in app.screen.selection

        app.screen.query_one("#profile-select", Select).value = ""  # the account ccc was started with
        await _settle(app, pilot)
        # The other account's own; the ticked one of "work" is marked as not there.
        assert await listed("#mcp-servers", "mcp_name", ["new-only", "old-only"]) == ["new-only", "old-only"]
        assert "not found here" in str(next(c for c in app.screen.query("#mcp-servers Checkbox")
                                            if c.mcp_name == "new-only").label)
        assert await listed("#plugin-list", "plugin_id", ["old@m"]) == ["old@m"]
        assert await listed("#agent-list", "agent_name", []) == []

        app.screen.query_one("#profile-select", Select).value = "work"
        await _settle(app, pilot)
        assert await listed("#mcp-servers", "mcp_name", ["new-only"]) == ["new-only"]
        await pilot.click("#launch-start")
        await _settle(app, pilot)
    queue = storage.get_queue(results[0])
    assert queue.profile == "work" and "--ccc-mcp=new-only" in queue.launch_flags
