"""The models a user can choose (Icenux/ccc_android#131): Anthropic's list with versions, not one written into ccc."""
import json
import time

from ccc import agents, launch_options, model_catalog, reviews

ANSWER = {"data": [
    {"id": "claude-sonnet-5-5", "display_name": "Claude Sonnet 5.5", "created_at": "2026-09-28T00:00:00Z"},
    {"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5", "created_at": "2026-09-21T00:00:00Z"},
    {"id": "claude-opus-4-5-20251101", "display_name": "Claude Opus 4.5", "created_at": "2025-11-24T00:00:00Z"},
    {"id": "claude-fable-5-2", "display_name": "Claude Fable 5.2", "created_at": "2026-11-09T00:00:00Z"},
    {"id": "gpt-x", "display_name": "Not Claude"},
    {"id": "claude-opus-5; rm -rf /", "display_name": "Bad"},
]}


def _listed(monkeypatch):
    monkeypatch.setattr(model_catalog, "fetch", lambda: model_catalog.parse(ANSWER))


def test_anthropics_list_by_family_newest_first_without_what_isnt_a_claude_model():
    assert [(m.id, m.name) for m in model_catalog.parse(ANSWER)] == [
        ("claude-opus-5-5", "Opus 5.5"), ("claude-opus-4-5-20251101", "Opus 4.5"),
        ("claude-sonnet-5-5", "Sonnet 5.5"), ("claude-fable-5-2", "Fable 5.2"),
    ]
    assert model_catalog.parse({"error": "x"}) == []


def test_the_list_is_kept_for_a_day_and_read_again_after(monkeypatch):
    calls = []
    monkeypatch.setattr(model_catalog, "fetch", lambda: calls.append(1) or model_catalog.parse(ANSWER))
    assert model_catalog.models()[0].name == "Opus 5.5"
    assert model_catalog.models()[0].name == "Opus 5.5"
    assert calls == [1]  # kept: asked once
    data = json.loads(model_catalog.CACHE_PATH.read_text())
    data["fetched_at"] = time.time() - model_catalog.MAX_AGE_SECONDS - 1
    model_catalog.CACHE_PATH.write_text(json.dumps(data))
    model_catalog.models()  # the old list at once, a new one asked for in the background
    # Until the background reading is over, list written: it writes after it asked, and one still running when the
    # test ends wrote its list into the next test's folder (whose "without any list" then failed now and then).
    for _ in range(100):
        if len(calls) == 2 and not model_catalog._refreshing:
            break
        time.sleep(0.05)
    assert calls == [1, 1] and not model_catalog._refreshing


def test_without_any_list_the_families_are_offered():
    assert [m.id for m in model_catalog.models()] == ["opus", "sonnet", "haiku", "fable"]
    group = next(g for g in launch_options.groups() if g.key == "model")
    assert [o.key for o in group.options] == ["model_opus", "model_sonnet", "model_haiku", "model_fable"]


def test_a_new_conversation_offers_every_model_with_its_version(monkeypatch):
    _listed(monkeypatch)
    group = next(g for g in launch_options.groups() if g.key == "model")
    assert [(o.key, o.label) for o in group.options][:2] == [
        ("model_id_claude-opus-5-5", "Opus 5.5"), ("model_id_claude-opus-4-5-20251101", "Opus 4.5")]
    selection = launch_options.toggle(frozenset({"session_new", "model_opus"}), "model_id_claude-opus-5-5", True)
    assert "model_opus" not in selection  # one model
    assert launch_options.persistent_flags(selection) == ["--model", "claude-opus-5-5"]
    assert launch_options.describe_flags(["--model", "claude-opus-5-5"]) == "Opus 5.5"
    other = launch_options.toggle(selection, "model_id_claude-sonnet-5-5", True)
    assert launch_options.persistent_flags(other) == ["--model", "claude-sonnet-5-5"]
    assert launch_options.toggle(other, "model_id_claude-sonnet-5-5", False) == frozenset({"session_new"})


def test_a_model_no_longer_listed_still_reads_well():
    assert model_catalog.label("claude-opus-4-5-20251101") == "Opus 4.5"
    assert model_catalog.label("claude-haiku-4-5") == "Haiku 4.5"
    assert model_catalog.label("opus") == "Opus"


def test_reviews_and_agents_offer_the_same_models(monkeypatch):
    _listed(monkeypatch)
    assert reviews.model_choices()[:2] == [("", "Same as the conversation"), ("claude-opus-5-5", "Opus 5.5")]
    assert agents.model_choices()[:3] == ["", "inherit", "claude-opus-5-5"]
    assert agents.valid_model("claude-opus-4-5-20251101") and agents.valid_model("sonnet")
    assert not agents.valid_model("gpt") and not agents.valid_model("claude-x; rm")
