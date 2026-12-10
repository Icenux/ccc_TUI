import json
from datetime import datetime, timedelta, timezone

from ccc.models import DeliveryMode
from ccc.session_usage import UsageCollector, parse_usage
from ccc.storage import Storage


def _line(msg_id, model="claude-opus-5-5", when=None, tokens=(10, 20, 30, 40), kind="assistant"):
    when = when or datetime.now(timezone.utc)
    return json.dumps({
        "type": kind,
        "timestamp": when.isoformat().replace("+00:00", "Z"),
        "message": {"id": msg_id, "model": model, "usage": {
            "input_tokens": tokens[0], "output_tokens": tokens[1],
            "cache_read_input_tokens": tokens[2], "cache_creation_input_tokens": tokens[3]}},
    }) + "\n"


def test_parse_dedupes_blocks_and_skips_synthetic_and_partial_line(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text(_line("m1") + _line("m1") + _line("m2", model="<synthetic>") + '{"type": "user"}\n' + _line("m3")[:20])
    records, offset = parse_usage(f, 0)
    assert [r.message_id for r in records] == ["m1"]
    assert records[0].input_tokens == 10 and records[0].cache_creation_tokens == 40
    # the incomplete last line is read once it's whole
    with f.open("a") as fh:
        fh.write(_line("m3")[20:])
    more, _ = parse_usage(f, offset)
    assert [r.message_id for r in more] == ["m3"]


def _rc_queue(storage, tmp_path, session="sess-rc", delivery=DeliveryMode.REMOTE_CONTROL):
    q = storage.create_queue(f"q-{session}", str(tmp_path), session, delivery_mode=delivery)
    return q


def test_collector_counts_only_rc_queues_since_creation_incl_subagents(tmp_path):
    storage = Storage(tmp_path / "h.db")
    projects = tmp_path / "projects" / "-x"
    projects.mkdir(parents=True)
    rc = _rc_queue(storage, tmp_path)
    headless = _rc_queue(storage, tmp_path, session="sess-h", delivery=DeliveryMode.HEADLESS)
    old = datetime.now(timezone.utc) - timedelta(days=3)
    (projects / "sess-rc.jsonl").write_text(_line("old", when=old) + _line("new1"))
    sub = projects / "sess-rc" / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-a.jsonl").write_text(_line("sub1", model="claude-haiku-5-5", tokens=(1, 1, 1, 1)))
    (projects / "sess-h.jsonl").write_text(_line("h1"))

    collector = UsageCollector(projects_root=tmp_path / "projects")
    collector.collect(storage)
    collector.collect(storage)  # idempotent
    assert storage.queue_token_total(rc.id) == 100 + 4
    assert storage.queue_token_total(headless.id) == 0
    by_model: dict[str, int] = {}
    for _day, _queue, model, tokens in storage.token_entries():
        by_model[model] = by_model.get(model, 0) + tokens
    assert by_model == {"claude-opus-5-5": 100, "claude-haiku-5-5": 4}

    # a fresh collector (daemon restart) re-reads from the start without double counting
    UsageCollector(projects_root=tmp_path / "projects").collect(storage)
    assert storage.queue_token_total(rc.id) == 104


def test_daily_totals_and_delete_include_session_usage(tmp_path):
    storage = Storage(tmp_path / "h.db")
    projects = tmp_path / "projects" / "-x"
    projects.mkdir(parents=True)
    rc = _rc_queue(storage, tmp_path)
    (projects / "sess-rc.jsonl").write_text(_line("m1"))
    UsageCollector(projects_root=tmp_path / "projects").collect(storage)
    today = datetime.now().date().isoformat()
    assert dict(storage.daily_token_totals()) == {today: 100}
    assert storage.queue_token_total(rc.id, day=datetime.now().date()) == 100
    storage.delete_queue(rc.id)
    assert [entry[2:] for entry in storage.token_entries()] == [("claude-opus-5-5", 100)]  # history survives


def test_collector_reads_the_newest_copy_of_a_moved_conversation(tmp_path, monkeypatch):
    # #416: after an account switch the old account keeps a stale copy; the usage is in the newest one.
    import os

    from ccc import profiles

    storage = Storage(tmp_path / "h.db")
    monkeypatch.setattr("ccc.transcript.PROJECTS_ROOT", tmp_path / "default")
    other = profiles.add("work", str(tmp_path / "claude-work"))
    rc = _rc_queue(storage, tmp_path)
    old = tmp_path / "default" / "-x" / "sess-rc.jsonl"
    new = other.config_dir / "projects" / "-x" / "sess-rc.jsonl"
    for path, lines in ((old, _line("a")), (new, _line("a") + _line("b"))):
        path.parent.mkdir(parents=True)
        path.write_text(lines)
    os.utime(old, (1000, 1000))
    sub = new.parent / "sess-rc" / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-a.jsonl").write_text(_line("s", tokens=(1, 1, 1, 1)))

    assert UsageCollector()._transcripts("sess-rc") == [new, sub / "agent-a.jsonl"]
    UsageCollector().collect(storage)
    assert storage.queue_token_total(rc.id) == 200 + 4
