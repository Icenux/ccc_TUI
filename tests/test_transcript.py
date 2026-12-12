import json
from datetime import datetime

from ccc.transcript import TranscriptEvent, find_transcript_path, parse_transcript_events


def _line(obj: dict) -> str:
    return json.dumps(obj) + "\n"


def test_transcript_event_fields():
    event = TranscriptEvent(kind="human", text="ahoj", timestamp=datetime(2026, 9, 4, 10, 30))
    assert event.kind == "human"
    assert event.text == "ahoj"
    assert event.timestamp == datetime(2026, 9, 4, 10, 30)


def test_find_transcript_path_locates_by_session_id(tmp_path, monkeypatch):
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path)
    project_dir = tmp_path / "-home-user-projekty-proj"
    project_dir.mkdir()
    transcript_file = project_dir / "9219c2bb-c393-4aed-ab94-fdab69a93891.jsonl"
    transcript_file.write_text("")

    found = find_transcript_path("9219c2bb-c393-4aed-ab94-fdab69a93891")
    assert found == transcript_file


def test_find_transcript_path_returns_none_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path)
    assert find_transcript_path("nonexistent-session-id") is None


def test_parses_human_text_turn(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(
        _line(
            {
                "type": "user",
                "message": {"role": "user", "content": "ahoj"},
                "timestamp": "2026-09-04T10:30:00.000Z",
            }
        )
    )
    events, offset = parse_transcript_events(path)
    assert len(events) == 1
    assert events[0].kind == "human"
    assert events[0].text == "ahoj"
    assert offset == path.stat().st_size


def test_user_turn_with_list_content_tool_result_is_not_human(tmp_path):
    # A "user" role entry whose content is a list of blocks is Claude's
    # own tool-result feedback being fed back into the model, not
    # something the human typed — must not appear as a human turn (it's
    # a tool_result event, shown under its tool call).
    path = tmp_path / "t.jsonl"
    path.write_text(
        _line(
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "content": "some output"}],
                },
                "timestamp": "2026-09-04T10:30:00.000Z",
            }
        )
    )
    events, _ = parse_transcript_events(path)
    assert [e.kind for e in events] == ["tool_result"]
    assert events[0].text == "some output"


def test_parses_assistant_text_block(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(
        _line(
            {
                "type": "assistant",
                "message": {"role": "assistant", "content": [{"type": "text", "text": "LIVEDELIVERY"}]},
                "timestamp": "2026-09-04T10:31:00.000Z",
            }
        )
    )
    events, _ = parse_transcript_events(path)
    assert len(events) == 1
    assert events[0].kind == "assistant_text"
    assert events[0].text == "LIVEDELIVERY"


def test_skips_thinking_block(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(
        _line(
            {
                "type": "assistant",
                "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "hmm"}]},
                "timestamp": "2026-09-04T10:31:00.000Z",
            }
        )
    )
    events, _ = parse_transcript_events(path)
    assert events == []


def test_parses_tool_use_block_with_truncated_preview(tmp_path):
    path = tmp_path / "t.jsonl"
    long_command = "x" * 200
    path.write_text(
        _line(
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "tool_use", "name": "Bash", "input": {"command": long_command}}
                    ],
                },
                "timestamp": "2026-09-04T10:31:00.000Z",
            }
        )
    )
    events, _ = parse_transcript_events(path)
    assert len(events) == 1
    assert events[0].kind == "tool_call"
    assert events[0].text.startswith("Bash: ")
    assert events[0].text.endswith("…")
    assert len(events[0].text) <= len("Bash: ") + 80 + 1


def test_skips_non_conversational_line_types(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(
        _line({"type": "cost-state", "sessionId": "x", "totalCostUSD": 0.1})
        + _line({"type": "system", "subtype": "init"})
    )
    events, _ = parse_transcript_events(path)
    assert events == []


def test_incremental_read_resumes_from_offset(tmp_path):
    path = tmp_path / "t.jsonl"
    first = _line({"type": "user", "message": {"role": "user", "content": "one"}, "timestamp": "2026-09-04T10:00:00.000Z"})
    path.write_text(first)
    events1, offset1 = parse_transcript_events(path)
    assert [e.text for e in events1] == ["one"]

    second = _line({"type": "user", "message": {"role": "user", "content": "two"}, "timestamp": "2026-09-04T10:01:00.000Z"})
    with open(path, "a") as f:
        f.write(second)

    events2, offset2 = parse_transcript_events(path, since_byte_offset=offset1)
    assert [e.text for e in events2] == ["two"]
    assert offset2 > offset1


def test_incomplete_trailing_line_not_consumed(tmp_path):
    path = tmp_path / "t.jsonl"
    complete = _line({"type": "user", "message": {"role": "user", "content": "one"}, "timestamp": "2026-09-04T10:00:00.000Z"})
    incomplete = '{"type": "user", "message": {"role": "user", "content": "cut off'  # no trailing newline, invalid JSON
    path.write_text(complete + incomplete)

    events, offset = parse_transcript_events(path)
    assert [e.text for e in events] == ["one"]
    assert offset == len(complete.encode("utf-8"))  # stopped before the incomplete line

    # once the line is completed (e.g. by the live process finishing its write), a
    # re-parse from the same offset picks it up
    with open(path, "a") as f:
        f.write(' resumed"}, "timestamp": "2026-09-04T10:02:00.000Z"}\n')
    events2, offset2 = parse_transcript_events(path, since_byte_offset=offset)
    assert len(events2) == 1
    assert events2[0].text == "cut off resumed"
    assert offset2 == path.stat().st_size


REAL_TRANSCRIPT_JSONL = "\n".join(
    [
        json.dumps(
            {
                "parentUuid": "ed53ba40-7450-472a-8afa-78574ee6d7a5",
                "isSidechain": False,
                "promptId": "3550a5ca-3778-49d6-973b-bed1e5eb4fc9",
                "type": "user",
                "message": {"role": "user", "content": "Reply with exactly one word: LIVEDELIVERY"},
                "uuid": "b705e8a4-a01e-4f31-8fea-122ed9d1cb1c",
                "timestamp": "2026-09-04T07:52:10.929Z",
                "cwd": "/home/user/projekty/proj",
                "sessionId": "9219c2bb-c393-4aed-ab94-fdab69a93891",
            }
        ),
        json.dumps(
            {
                "parentUuid": "b11cb09d-dd40-4e2e-857f-678e807a3f09",
                "isSidechain": False,
                "message": {
                    "model": "claude-sonnet-5",
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "thinking", "thinking": "", "signature": "abc"}],
                },
                "type": "assistant",
                "uuid": "9271aa1c-dcd0-4e6f-87a9-c907c12fd19c",
                "timestamp": "2026-09-04T07:52:15.000Z",
            }
        ),
        json.dumps(
            {
                "parentUuid": "9271aa1c-dcd0-4e6f-87a9-c907c12fd19c",
                "isSidechain": False,
                "message": {
                    "model": "claude-sonnet-5",
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "text", "text": "LIVEDELIVERY"}],
                    "stop_reason": "end_turn",
                },
                "type": "assistant",
                "uuid": "1e677807-4ce1-4254-98d4-dc6e9e426551",
                "timestamp": "2026-09-04T07:52:21.000Z",
            }
        ),
    ]
) + "\n"


def test_parses_real_captured_transcript_shape(tmp_path):
    path = tmp_path / "real.jsonl"
    path.write_text(REAL_TRANSCRIPT_JSONL)

    events, offset = parse_transcript_events(path)

    assert offset == path.stat().st_size
    assert [(e.kind, e.text) for e in events] == [
        ("human", "Reply with exactly one word: LIVEDELIVERY"),
        ("assistant_text", "LIVEDELIVERY"),
    ]


import os
import time

from ccc.transcript import encode_project_dir, list_sessions_for_directory


def _session_line(kind, content, ts="2026-10-12T10:00:00.000Z"):
    if kind == "user":
        return json.dumps({"type": "user", "message": {"role": "user", "content": content}, "timestamp": ts}) + "\n"
    return json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": content}]}, "timestamp": ts}) + "\n"


def test_encode_project_dir():
    assert encode_project_dir("/home/user/projekty/my_proj.1") == "-home-user-projekty-my-proj-1"
    assert encode_project_dir("/a/b_c.d") == "-a-b-c-d"


def test_lists_sessions_newest_first_via_path_and_realpath(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", root)
    real = tmp_path / "real"; real.mkdir()
    link = tmp_path / "link"; link.symlink_to(real)
    d1 = root / encode_project_dir(str(link)); d1.mkdir(parents=True)
    d2 = root / encode_project_dir(str(real)); d2.mkdir(parents=True)
    (d1 / "old.jsonl").write_text(_session_line("user", "first old") + _session_line("assistant", "ok"))
    time.sleep(0.01)
    (d2 / "new.jsonl").write_text(_session_line("user", "<command-name>x</command-name>") + _session_line("user", "real prompt"))
    (d2 / "empty.jsonl").write_text(_session_line("assistant", "no human"))
    os.utime(d1 / "old.jsonl", (1, 1))
    sessions = list_sessions_for_directory(str(link))
    assert [s.session_id for s in sessions] == ["new", "old"]
    assert sessions[0].first_prompt == "real prompt"
    assert sessions[1].message_count == 2


def test_last_human_text(tmp_path, monkeypatch):
    from ccc.transcript import last_human_text

    root = tmp_path / "projects"
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", root)
    (root / "-x").mkdir(parents=True)
    (root / "-x" / "sid.jsonl").write_text(
        _session_line("user", "first") + _session_line("assistant", "ok") + _session_line("user", "second")
    )
    assert last_human_text("sid") == "second"
    assert last_human_text("missing") is None


def test_tool_call_carries_id_and_full_input_and_result_is_paired(tmp_path):
    long_cmd = "echo " + "x" * 200
    lines = [
        {"type": "assistant", "timestamp": "2026-10-13T10:00:00.000Z",
         "message": {"content": [{"type": "tool_use", "id": "tu_1", "name": "Bash", "input": {"command": long_cmd}}]}},
        {"type": "user", "timestamp": "2026-10-13T10:00:01.000Z",
         "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": "out line"}]}},
        {"type": "user", "timestamp": "2026-10-13T10:00:02.000Z",
         "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu_2",
                                                   "content": [{"type": "text", "text": "a"}, {"type": "image"}, {"type": "text", "text": "b"}]}]}},
    ]
    path = tmp_path / "t.jsonl"
    path.write_text("".join(json.dumps(l) + "\n" for l in lines))
    events, _ = parse_transcript_events(path)
    call, result, result2 = events
    assert call.kind == "tool_call" and call.tool_use_id == "tu_1"
    assert call.text.endswith("…") and long_cmd in call.detail
    assert result.kind == "tool_result" and result.tool_use_id == "tu_1" and result.text == "out line"
    assert result2.text == "a\nb"


def test_tool_result_is_truncated(tmp_path):
    from ccc.transcript import TOOL_RESULT_MAX_CHARS

    path = tmp_path / "t.jsonl"
    path.write_text(json.dumps({"type": "user", "timestamp": "2026-10-13T10:00:01.000Z",
        "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "y" * 10000}]}}) + "\n")
    events, _ = parse_transcript_events(path)
    assert len(events[0].text) <= TOOL_RESULT_MAX_CHARS + 40 and "truncated" in events[0].text


def test_session_summary_counts_only_messages(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", root)
    d = root / encode_project_dir("/p"); d.mkdir(parents=True)
    tool_result = json.dumps({"type": "user", "timestamp": "2026-10-13T10:00:01.000Z",
        "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]}}) + "\n"
    (d / "s.jsonl").write_text(_session_line("user", "hi") + tool_result + _session_line("assistant", "ok"))
    assert list_sessions_for_directory("/p")[0].message_count == 2


def test_a_session_counts_only_for_the_folder_its_transcript_says(tmp_path, monkeypatch):
    import json
    from ccc import transcript

    monkeypatch.setattr(transcript, "PROJECTS_ROOT", tmp_path / "projects")
    real, lookalike = tmp_path / "a" / "b-c", tmp_path / "a" / "b" / "c"
    real.mkdir(parents=True)
    lookalike.mkdir(parents=True)
    folder = tmp_path / "projects" / transcript.encode_project_dir(str(real))
    folder.mkdir(parents=True)
    (folder / "s1.jsonl").write_text(json.dumps({"type": "user", "cwd": str(real)}) + "\n")
    assert transcript.session_recorded_in("s1", str(real))
    assert not transcript.session_recorded_in("s1", str(tmp_path / "other"))
    assert not transcript.session_recorded_in("nope", str(real))


def test_a_folder_with_the_same_encoded_name_does_not_pass(tmp_path, monkeypatch):
    import json
    from ccc import transcript

    monkeypatch.setattr(transcript, "PROJECTS_ROOT", tmp_path / "projects")
    one, two = tmp_path / "x.y", tmp_path / "x-y"
    one.mkdir()
    two.mkdir()
    assert transcript.encode_project_dir(str(one)) == transcript.encode_project_dir(str(two))
    folder = tmp_path / "projects" / transcript.encode_project_dir(str(one))
    folder.mkdir(parents=True)
    (folder / "s1.jsonl").write_text(json.dumps({"type": "user", "cwd": str(one)}) + "\n")
    assert transcript.session_recorded_in("s1", str(one))
    assert not transcript.session_recorded_in("s1", str(two))


# --- lines that can't be read, prompts with attachments, Claude Code's own lines ------------------------------------


def test_a_line_that_cannot_be_read_is_skipped_not_fatal(tmp_path):
    path = tmp_path / "t.jsonl"
    good = {"type": "user", "message": {"role": "user", "content": "ahoj"}, "timestamp": "2026-09-04T10:30:00.000Z"}
    path.write_text(
        _line(good)
        + "[1, 2, 3]\n"  # JSON, but no object
        + '"just a string"\n'
        + "null\n"
        + _line({**good, "timestamp": "yesterday"})  # no time
        + _line({**good, "timestamp": 1757000000})
        + _line({**good, "message": "not an object"})
        + "{broken\n"
        + _line({**good, "message": {"role": "user", "content": "na shledanou"}})
    )
    events, offset = parse_transcript_events(path)
    assert [e.text for e in events] == ["ahoj", "na shledanou"]
    assert offset == path.stat().st_size  # the bad lines are behind us: not read again and again


def test_a_prompt_with_an_attachment_is_a_human_message(tmp_path, monkeypatch):
    from ccc.transcript import last_human_text

    root = tmp_path / "projects"
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", root)
    (root / "-x").mkdir(parents=True)
    content = [{"type": "text", "text": "What is on the picture?"},
               {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}]
    (root / "-x" / "sid.jsonl").write_text(
        _line({"type": "user", "message": {"role": "user", "content": "first"}, "timestamp": "2026-09-04T10:30:00.000Z"})
        + _line({"type": "user", "message": {"role": "user", "content": content}, "timestamp": "2026-09-04T10:31:00.000Z"})
    )
    events, _offset = parse_transcript_events(root / "-x" / "sid.jsonl")
    assert [(e.kind, e.text) for e in events] == [("human", "first"), ("human", "What is on the picture?")]
    assert last_human_text("sid") == "What is on the picture?"


def test_claude_codes_own_meta_lines_are_no_human_message(tmp_path, monkeypatch):
    from ccc.transcript import last_human_text, list_sessions_for_directory

    root = tmp_path / "projects"
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", root)
    project = tmp_path / "proj"
    project.mkdir()
    folder = root / encode_project_dir(str(project))
    folder.mkdir(parents=True)
    meta = {"type": "user", "isMeta": True, "timestamp": "2026-09-04T10:32:00.000Z"}
    (folder / "sid.jsonl").write_text(
        _line({**meta, "message": {"role": "user", "content": "Caveat: the messages below were generated by a command."}})
        + _line({"type": "user", "message": {"role": "user", "content": "do work"}, "timestamp": "2026-09-04T10:33:00.000Z"})
        + _line({**meta, "message": {"role": "user", "content": [{"type": "text", "text": "Base directory for this skill"}]}})
    )
    assert last_human_text("sid") == "do work"  # what the daemon compares with the prompt it sent
    [summary] = list_sessions_for_directory(str(project))
    assert (summary.first_prompt, summary.message_count) == ("do work", 1)


def test_claude_codes_summary_after_compacting_is_only_a_mark(tmp_path):
    """The summary Claude Code writes after compacting the context is a user line nobody wrote: only a mark that the
    context was compacted, not the person's message (ccc_android#126)."""
    path = tmp_path / "sid.jsonl"
    path.write_text(
        _line({"type": "user", "message": {"role": "user", "content": "do work"}, "timestamp": "2026-09-04T10:33:00.000Z"})
        + _line({"type": "user", "isCompactSummary": True, "isVisibleInTranscriptOnly": True,
                 "message": {"role": "user", "content": "This session is being continued from a previous conversation…"},
                 "timestamp": "2026-09-04T11:00:00.000Z"})
        + _line({"type": "user", "message": {"role": "user", "content": "go on"}, "timestamp": "2026-09-04T11:01:00.000Z"})
    )
    events, _offset = parse_transcript_events(path)
    assert [(e.kind, e.text) for e in events] == [("human", "do work"), ("compact", ""), ("human", "go on")]


def test_a_slash_command_and_what_it_printed_are_their_own_events(tmp_path):
    """Any slash command Claude Code wrote into the transcript is a "command" ("/model Opus"), what it printed a
    "command_output" without colours, the caveat for the model nothing. A message written after a command in the
    same line stays the person's message (ccc_android#132)."""
    command = ("<command-name>/remote-control</command-name>\n            <command-message>remote-control</command-message>"
               "\n            <command-args></command-args>\n")
    path = tmp_path / "sid.jsonl"
    path.write_text(
        _line({"type": "user", "message": {"role": "user", "content": "<local-command-caveat>Caveat: run directly in Claude"
                                                                    " Code.</local-command-caveat>"},
               "timestamp": "2026-09-04T10:30:00.000Z"})
        + _line({"type": "user", "message": {"role": "user", "content": "<command-name>/model</command-name>\n"
                 "            <command-message>model</command-message>\n            <command-args>Opus</command-args>"},
                 "timestamp": "2026-09-04T10:31:00.000Z"})
        + _line({"type": "user", "message": {"role": "user", "content": "<local-command-stdout>Set model to \x1b[1mOpus 5.5"
                                                                      "\x1b[22m</local-command-stdout>"},
                 "timestamp": "2026-09-04T10:31:01.000Z"})
        + _line({"type": "user", "message": {"role": "user", "content": [
            {"type": "text", "text": command}, {"type": "text", "text": "<local-command-stdout></local-command-stdout>\n"},
            {"type": "text", "text": "OK, now the tests"}]}, "timestamp": "2026-09-04T10:32:00.000Z"})
        + _line({"type": "user", "message": {"role": "user", "content": "<command-message>pr-description is running…"
                 "</command-message>\n<command-name>/pr-description</command-name>\n<command-args>main</command-args>"},
                 "timestamp": "2026-09-04T10:33:00.000Z"})
        + _line({"type": "user", "message": {"role": "user", "content": "what does <command-name> mean?"},
                 "timestamp": "2026-09-04T10:34:00.000Z"})
    )
    events, _offset = parse_transcript_events(path)
    assert [(e.kind, e.text) for e in events] == [
        ("command", "/model Opus"), ("command_output", "Set model to Opus 5.5"),
        ("command", "/remote-control"), ("human", "OK, now the tests"),
        ("command", "/pr-description main"), ("human", "what does <command-name> mean?"),
    ]


def test_the_default_transcripts_are_where_claude_code_keeps_them(tmp_path, monkeypatch):
    """Started with CLAUDE_CONFIG_DIR, the account's transcripts are in that folder, not in ~/.claude (#375)."""
    from ccc import transcript

    monkeypatch.setattr(transcript, "PROJECTS_ROOT", None)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    assert transcript.project_roots() == [tmp_path / "config" / "projects"]
    assert transcript.every_project_root()[0] == tmp_path / "config" / "projects"


def test_tool_preview_shows_the_main_input_as_written():
    from ccc.transcript import tool_preview

    assert tool_preview({"command": "sed -n 1,5p a.py", "description": "Show lines"}) == "sed -n 1,5p a.py"
    assert tool_preview({"command": "python3 - <<'EOF'\nprint(1)\nEOF"}) == "python3 - <<'EOF' …"
    assert tool_preview({"file_path": "src/a.py", "old_string": "x"}) == "src/a.py"
    assert tool_preview({"pattern": "def main", "path": "src"}) == "def main"
    assert tool_preview({"todos": []}) == '{"todos": []}'


def test_find_transcript_prefers_the_newest_copy(tmp_path, monkeypatch):
    # #416: a conversation moved to another account has a copy in both; the live one is the newest.
    import os

    from ccc import profiles

    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path / "default")
    other = profiles.add("work", str(tmp_path / "claude-work"))
    session = "9219c2bb-c393-4aed-ab94-fdab69a93891"
    old = tmp_path / "default" / "-p" / f"{session}.jsonl"
    new = other.config_dir / "projects" / "-p" / f"{session}.jsonl"
    for path in (old, new):
        path.parent.mkdir(parents=True)
        path.write_text("")
    os.utime(old, (1000, 1000))
    os.utime(new, (2000, 2000))
    assert find_transcript_path(session) == new
    os.utime(old, (3000, 3000))
    assert find_transcript_path(session) == old
