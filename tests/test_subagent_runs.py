"""Runs of Claude Code subagents read from the transcripts (ccc.subagent_runs, #286)."""
import json
import os
import time

import pytest

from ccc import subagent_runs as sr

SESSION = "11111111-2222-3333-4444-555555555555"


def line(**data):
    return json.dumps(data) + "\n"


def tool_use(id_, name, at, **inp):
    return line(type="assistant", timestamp=at, message={"id": "m" + id_, "role": "assistant", "model": "claude-sonnet-5-5",
                "usage": {"input_tokens": 10, "output_tokens": 5},
                "content": [{"type": "tool_use", "id": id_, "name": name, "input": inp}]})


def tool_result(id_, at, text="ok", error=False, **extra):
    return line(type="user", timestamp=at, message={"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": id_, "content": text, "is_error": error}]}, **extra)


@pytest.fixture
def session(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    project = root / "-work-shop"
    subs = project / SESSION / "subagents"
    subs.mkdir(parents=True)
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", root)
    monkeypatch.setattr("ccc.transcript.profiles.list_profiles", lambda: [])
    main = project / f"{SESSION}.jsonl"

    def agent(agent_id, tool_use_id, description, lines, finished=True, depth=1):
        (subs / f"agent-{agent_id}.jsonl").write_text("".join(lines), encoding="utf-8")
        (subs / f"agent-{agent_id}.meta.json").write_text(json.dumps({
            "agentType": "Explore", "description": description, "toolUseId": tool_use_id, "finished": finished,
            "spawnDepth": depth, "requestShape": "background"}), encoding="utf-8")

    return type("S", (), {"main": main, "agent": staticmethod(agent), "subs": subs})


def test_a_session_without_a_transcript_has_no_runs(session):
    assert sr.read_runs("00000000-0000-0000-0000-000000000000") == []


def test_a_finished_run_has_prompt_steps_result_and_tokens(session):
    session.main.write_text(
        tool_use("toolu_A", "Agent", "2026-11-01T10:00:00Z", description="Find usages", prompt="Look for foo",
                 subagent_type="Explore", run_in_background=True)
        + tool_result("toolu_A", "2026-11-01T10:00:01Z", toolUseResult={"status": "async_launched", "agentId": "aaa"})
        + line(type="queue-operation", timestamp="2026-11-01T10:01:00Z", content=(
            "<task-notification><task-id>aaa</task-id><status>completed</status><result>Found 3.</result>"
            "<usage><subagent_tokens>1234</subagent_tokens><tool_uses>2</tool_uses><duration_ms>50000</duration_ms>"
            "</usage></task-notification>")), encoding="utf-8")
    session.agent("aaa", "toolu_A", "Find usages", [
        line(type="user", timestamp="2026-11-01T10:00:02Z", message={"role": "user", "content": "Look for foo"}),
        tool_use("t1", "Grep", "2026-11-01T10:00:03Z", pattern="foo"),
        tool_result("t1", "2026-11-01T10:00:05Z", "a.py:1"),
        tool_use("t2", "Bash", "2026-11-01T10:00:06Z", command="pytest -q"),
        tool_result("t2", "2026-11-01T10:00:16Z", "Exit code 1\nboom", error=True),
        line(type="assistant", timestamp="2026-11-01T10:00:20Z", message={"id": "end", "role": "assistant",
             "content": [{"type": "text", "text": "Found 3 places."}], "usage": {"input_tokens": 1, "output_tokens": 1}}),
    ])
    [run] = sr.read_runs(SESSION)
    assert (run.id, run.parent_id, run.kind, run.description) == ("aaa", "", "Explore", "Find usages")
    assert run.status == sr.DONE and run.prompt == "Look for foo" and run.result == "Found 3."
    assert run.tokens == 1234 and run.tool_count == 2 and run.background
    assert run.duration_ms == 18000  # first to last line of its own transcript
    grep, bash = run.steps
    assert (grep.tool, grep.arg, grep.offset_ms, grep.duration_ms, grep.error) == ("Grep", "foo", 1000, 2000, "")
    assert (bash.tool, bash.arg, bash.duration_ms, bash.error) == ("Bash", "pytest -q", 10000, "Exit code 1")
    assert run.as_dict()["status"] == "done" and "steps" not in run.as_dict()
    assert len(run.as_dict(detail=True)["steps"]) == 2


def test_a_run_started_by_a_subagent_hangs_under_its_parent(session):
    session.main.write_text(tool_use("toolu_A", "Agent", "2026-11-01T10:00:00Z", description="outer", prompt="p"),
                            encoding="utf-8")
    session.agent("aaa", "toolu_A", "outer", [
        line(type="user", timestamp="2026-11-01T10:00:01Z", message={"role": "user", "content": "p"}),
        tool_use("toolu_B", "Agent", "2026-11-01T10:00:02Z", description="inner", prompt="q"),
        tool_result("toolu_B", "2026-11-01T10:00:09Z", toolUseResult={"status": "completed", "agentId": "bbb"}),
    ])
    session.agent("bbb", "toolu_B", "inner", [
        line(type="user", timestamp="2026-11-01T10:00:03Z", message={"role": "user", "content": "q"}),
        line(type="assistant", timestamp="2026-11-01T10:00:08Z", message={"id": "x", "role": "assistant",
             "content": [{"type": "text", "text": "done"}]}),
    ], depth=2)
    outer, inner = sr.read_runs(SESSION)
    assert (outer.parent_id, outer.depth) == ("", 1)
    assert (inner.parent_id, inner.depth) == ("aaa", 2)
    assert outer.steps[0].agent_id == "bbb"  # the `Agent` step leads to the nested run


def test_an_unfinished_run_runs_until_it_has_been_silent_too_long(session):
    session.main.write_text(tool_use("toolu_A", "Agent", "2026-11-01T10:00:00Z", description="d", prompt="p"),
                            encoding="utf-8")
    session.agent("aaa", "toolu_A", "d", [line(type="user", timestamp="2026-11-01T10:00:01Z",
                                               message={"role": "user", "content": "p"})], finished=False)
    file = session.subs / "agent-aaa.jsonl"
    assert sr.read_runs(SESSION)[0].status == sr.RUNNING
    old = time.time() - sr.STALE_SECONDS - 60
    os.utime(file, (old, old))
    assert sr.read_runs(SESSION)[0].status == sr.STOPPED


def test_a_failed_notification_marks_the_run_as_an_error(session):
    session.main.write_text(
        tool_use("toolu_A", "Agent", "2026-11-01T10:00:00Z", description="d", prompt="p")
        + line(type="queue-operation", timestamp="2026-11-01T10:01:00Z",
               content="<task-notification><task-id>aaa</task-id><status>failed</status><result>x</result>"
                       "</task-notification>"), encoding="utf-8")
    session.agent("aaa", "toolu_A", "d", [line(type="user", timestamp="2026-11-01T10:00:01Z",
                                               message={"role": "user", "content": "p"})])
    assert sr.find_run(SESSION, "aaa").status == sr.ERROR
    assert sr.find_run(SESSION, "nope") is None


# --- over the API ---------------------------------------------------------------------------


def test_the_api_lists_runs_with_a_summary_and_gives_one_in_detail(session, tmp_path):
    from ccc import api
    from ccc.storage import Storage

    storage = Storage(str(tmp_path / "ccc.db"))
    queue = storage.create_queue("shop", str(tmp_path), SESSION)
    session.main.write_text(tool_use("toolu_A", "Agent", "2026-11-01T10:00:00Z", description="d", prompt="p"),
                            encoding="utf-8")
    session.agent("aaa", "toolu_A", "d", [
        line(type="user", timestamp="2026-11-01T10:00:01Z", message={"role": "user", "content": "p"}),
        tool_use("t1", "Read", "2026-11-01T10:00:02Z", file_path="/x"),
        tool_result("t1", "2026-11-01T10:00:03Z"),
    ])
    server = api.Api(storage)
    status, listed = server.route("GET", f"/api/v1/conversations/{queue.id}/subagents", {}, {})
    assert status == 200 and listed["summary"]["total"] == 1 and listed["summary"]["running"] == 0
    assert listed["runs"][0]["id"] == "aaa" and "steps" not in listed["runs"][0]
    status, one = server.route("GET", f"/api/v1/conversations/{queue.id}/subagents/aaa", {}, {})
    assert one["prompt"] == "p" and one["steps"][0]["tool"] == "Read"
    with pytest.raises(api.ApiError) as missing:
        server.route("GET", f"/api/v1/conversations/{queue.id}/subagents/zzz", {}, {})
    assert missing.value.status == 404


# --- the TUI view ----------------------------------------------------------------------------


def test_the_tree_puts_a_nested_run_under_its_parent_and_a_fold_hides_it():
    from datetime import datetime, timezone

    from ccc.tui import subagents as view

    def run(id_, parent):
        return sr.Run(id=id_, parent_id=parent, kind="Explore", description=id_,
                      started=datetime(2026, 11, 1, 10, 0, int(id_[-1]), tzinfo=timezone.utc))

    runs = [run("a1", ""), run("b2", "a1"), run("c3", "")]
    assert [(r.id, prefix) for r, prefix in view.tree_order(runs, set())] == [
        ("a1", ""), ("b2", "└─ "), ("c3", "")]  # the conversation's own runs are the roots
    assert [prefix for _, prefix in view.tree_order(runs, set(), root=True)] == ["├─ ", "│  └─ ", "└─ "]
    assert [r.id for r, _ in view.tree_order(runs, {"a1"})] == ["a1", "c3"]
    assert view.duration(423000) == "7m03s" and view.tokens(186400) == "186k" and view.tokens(950) == "950"


@pytest.mark.asyncio
async def test_the_panel_lists_the_runs_and_shows_the_selected_one(session):
    from textual.app import App
    from textual.widgets import DataTable

    from ccc.tui import subagents as view
    from ccc.tui.subagents import SubagentsPanel

    session.main.write_text(tool_use("toolu_A", "Agent", "2026-11-01T10:00:00Z", description="Find usages",
                                     prompt="Look for foo"), encoding="utf-8")
    session.agent("aaa", "toolu_A", "Find usages", [
        line(type="user", timestamp="2026-11-01T10:00:01Z", message={"role": "user", "content": "Look for foo"}),
        tool_use("t1", "Bash", "2026-11-01T10:00:02Z", command="pytest"),
        tool_result("t1", "2026-11-01T10:00:04Z", "Exit code 1", error=True),
    ])

    class Host(App):
        def compose(self):
            yield SubagentsPanel(SESSION, "shop")

    async with Host().run_test() as pilot:
        await pilot.pause()
        panel = pilot.app.query_one(SubagentsPanel)
        table = panel.query_one("#sa-table", DataTable)
        # The conversation is the root row; the cursor starts on its first subagent.
        assert table.row_count == 2 and panel.selected == "aaa"
        assert table.coordinate_to_cell_key((0, 0)).row_key.value == view.MAIN
        assert "Find usages" in str(table.get_cell("aaa", "name"))
        await pilot.press("tab")  # Prompt -> Steps
        await pilot.pause()
        steps = panel.query_one("#sa-steps", DataTable)
        assert panel.tab == "steps" and steps.row_count == 1


# --- the time axis (#286: times over the timeline, not a row of dots) ---------------------------------------------


@pytest.fixture
def utc(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_the_axis_has_round_times_that_fit(utc):
    from datetime import datetime, timezone

    from ccc.tui import subagents as view

    start = datetime(2026, 11, 1, 14, 26, 38, tzinfo=timezone.utc)
    marks = view.ticks(start, 418_000, 48)  # 6m58s on 48 cells: a minute is too narrow for a label, so two
    assert [label for _, label in marks] == ["14:28", "14:30", "14:32"]
    assert view.ticks(start, 418_000, 100)[0][1] == "14:27"  # wider: every minute
    assert all(b - a >= 8 for (a, _), (b, _) in zip(marks, marks[1:]))
    header = view.axis_header(marks, 48).plain
    assert len(header) == 48 and header.index("14:28") == marks[0][0] and header.split() == [label for _, label in marks]
    short = view.ticks(start, 20_000, 48)  # 20 s: seconds are shown
    assert short and all(len(label) == 8 and label.startswith("14:26:") or label.startswith("14:27:")
                         for _, label in short)
    assert view.ticks(start, 3 * 3_600_000, 30)[0][1] in ("15:00", "16:00")  # long: whole hours
    assert view.axis_header([(0, "14:27"), (3, "14:28"), (45, "14:29")], 48).plain.split() == ["14:27"]


def test_the_timeline_draws_the_bar_over_a_grid_not_dots():
    from datetime import datetime, timezone

    from ccc.tui import subagents as view

    begin = datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)
    run = sr.Run(id="a", parent_id="", kind="Explore", description="", status=sr.DONE,
                 started=begin.replace(minute=1), duration_ms=60_000)
    line_ = view.timeline(run, begin, 240_000, width=40, grid=[0, 10, 20, 30])
    assert "·" not in line_.plain and len(line_.plain) == 40
    assert line_.plain[10:21] == "█" * 11 and line_.plain[0] == line_.plain[30] == "│"


@pytest.mark.asyncio
async def test_the_panel_shows_times_and_stretches_the_axis(session, utc):
    from textual.app import App
    from textual.widgets import DataTable

    from ccc.tui import subagents as view
    from ccc.tui.subagents import SubagentsPanel

    session.main.write_text(tool_use("toolu_A", "Agent", "2026-11-01T10:00:00Z", description="Find usages",
                                     prompt="Look for foo", subagent_type="Explore"), encoding="utf-8")
    session.agent("aaa", "toolu_A", "Find usages", [
        line(type="user", timestamp="2026-11-01T10:00:01Z", message={"role": "user", "content": "Look for foo"}),
        tool_use("t1", "Bash", "2026-11-01T10:00:02Z", command="pytest"),
        tool_result("t1", "2026-11-01T10:03:04Z", "ok"),
    ])

    class Host(App):
        def compose(self):
            yield SubagentsPanel(SESSION, "shop")

    widths = []
    for size in ((120, 40), (200, 40)):
        async with Host().run_test(size=size) as pilot:
            await pilot.pause()
            panel = pilot.app.query_one(SubagentsPanel)
            table = panel.query_one("#sa-table", DataTable)
            axis = table.columns["axis"]
            assert "10:01" in str(axis.label) and "·" not in str(table.get_cell("aaa", "axis"))
            assert str(table.get_cell("aaa", "name")).startswith("└─ Explore · Find usages")
            widths.append(axis.get_render_width(table))
            await pilot.press("up", "left")  # fold the conversation: only its own row is left
            await pilot.pause()
            assert table.row_count == 1 and panel.selected == view.MAIN
    assert widths[1] > widths[0] + 60  # a wider window, a longer axis


def test_a_run_whose_id_is_all_digits_is_found_over_the_api(session, tmp_path):
    from ccc import api
    from ccc.storage import Storage

    storage = Storage(str(tmp_path / "ccc.db"))
    queue = storage.create_queue("shop", str(tmp_path), SESSION)
    session.main.write_text(tool_use("toolu_A", "Agent", "2026-11-01T10:00:00Z", description="d", prompt="p"),
                            encoding="utf-8")
    session.agent("0042", "toolu_A", "d", [
        line(type="user", timestamp="2026-11-01T10:00:01Z", message={"role": "user", "content": "p"})])
    server = api.Api(storage)
    assert server.route("GET", f"/api/v1/conversations/{queue.id}/subagents/0042", {}, {})[1]["id"] == "0042"
    assert server.subagent_run(queue.id, "0042")["id"] == "0042"
    with pytest.raises(api.ApiError) as missing:
        server.route("GET", f"/api/v1/conversations/{queue.id}/subagents/42", {}, {})
    assert missing.value.status == 404
