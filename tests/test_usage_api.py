import json
import time
from datetime import datetime, timezone

from ccc import usage_api
from ccc.usage_api import (
    ModelUsage,
    ProUsage,
    WindowUsage,
    _parse_per_model,
    get_pro_usage,
    parse_window,
)


def test_parse_window_valid():
    window = parse_window({"utilization": 30.0, "resets_at": "2026-09-03T23:29:59.981152+00:00"})
    assert window.utilization_pct == 30.0
    assert window.resets_at.year == 2026


def test_parse_window_missing_fields_returns_none():
    assert parse_window(None) is None
    assert parse_window({}) is None
    assert parse_window({"utilization": 30.0}) is None  # no resets_at


def test_parse_per_model_from_limits_array():
    data = {
        "limits": [
            {"kind": "session", "group": "session", "percent": 30, "scope": None, "resets_at": "2026-09-03T23:29:59+00:00"},
            {
                "kind": "weekly_scoped",
                "group": "weekly",
                "percent": 62,
                "scope": {"model": {"display_name": "Opus"}},
                "resets_at": "2026-09-04T12:59:59+00:00",
            },
        ]
    }
    models = _parse_per_model(data)
    assert len(models) == 1
    assert models[0].model == "Opus"
    assert models[0].utilization_pct == 62


def test_parse_per_model_falls_back_to_named_fields_when_no_scoped_limits():
    data = {
        "limits": [{"kind": "weekly_all", "percent": 48, "scope": None, "resets_at": "2026-09-04T12:59:59+00:00"}],
        "seven_day_opus": {"utilization": 10.0, "resets_at": "2026-09-04T12:59:59+00:00"},
        "seven_day_sonnet": None,
    }
    models = _parse_per_model(data)
    assert len(models) == 1
    assert models[0].model == "Opus"
    assert models[0].utilization_pct == 10.0


def test_parse_per_model_empty_when_nothing_populated():
    data = {"limits": [{"kind": "weekly_all", "percent": 48, "scope": None, "resets_at": "x"}]}
    assert _parse_per_model(data) == []


def test_get_pro_usage_no_token_returns_none(monkeypatch, tmp_path):
    monkeypatch.setattr(usage_api, "CACHE_PATH", tmp_path / "usage_cache.json")
    monkeypatch.setattr(usage_api, "_read_oauth_token", lambda path=None: None)
    assert get_pro_usage() is None


def test_get_pro_usage_fetches_and_caches(monkeypatch, tmp_path):
    cache_path = tmp_path / "usage_cache.json"
    monkeypatch.setattr(usage_api, "CACHE_PATH", cache_path)
    monkeypatch.setattr(usage_api, "_read_oauth_token", lambda path=None: "fake-token")

    calls = {"n": 0}

    def fake_fetch(token):
        calls["n"] += 1
        return ProUsage(
            five_hour=WindowUsage(30.0, datetime(2026, 9, 3, 23, 29)),
            seven_day=WindowUsage(47.0, datetime(2026, 9, 4, 12, 59)),
            per_model=[ModelUsage("Opus", 62.0, datetime(2026, 9, 4, 12, 59))],
        )

    monkeypatch.setattr(usage_api, "fetch_live_usage", fake_fetch)

    usage = get_pro_usage()
    assert usage.five_hour.utilization_pct == 30.0
    assert usage.per_model[0].model == "Opus"
    assert calls["n"] == 1
    assert cache_path.exists()

    # second call within TTL should hit the cache, not fetch again
    usage2 = get_pro_usage()
    assert usage2.five_hour.utilization_pct == 30.0
    assert usage2.per_model[0].model == "Opus"
    assert calls["n"] == 1


def test_get_pro_usage_expired_cache_refetches(monkeypatch, tmp_path):
    cache_path = tmp_path / "usage_cache.json"
    monkeypatch.setattr(usage_api, "CACHE_PATH", cache_path)
    monkeypatch.setattr(usage_api, "_read_oauth_token", lambda path=None: "fake-token")
    cache_path.write_text(
        json.dumps(
            {
                "timestamp": time.time() - 999,
                "data": {
                    "five_hour": {"utilization": 1.0, "resets_at": "2026-09-03T23:29:59+00:00"},
                    "seven_day": None,
                    "per_model": [],
                },
            }
        )
    )

    calls = {"n": 0}

    def fake_fetch(token):
        calls["n"] += 1
        return ProUsage(five_hour=WindowUsage(99.0, datetime(2026, 9, 3, 23, 29)), seven_day=None, per_model=[])

    monkeypatch.setattr(usage_api, "fetch_live_usage", fake_fetch)

    usage = get_pro_usage()
    assert usage.five_hour.utilization_pct == 99.0
    assert calls["n"] == 1


def test_get_pro_usage_force_refresh_bypasses_cache(monkeypatch, tmp_path):
    cache_path = tmp_path / "usage_cache.json"
    monkeypatch.setattr(usage_api, "CACHE_PATH", cache_path)
    monkeypatch.setattr(usage_api, "_read_oauth_token", lambda path=None: "fake-token")
    cache_path.write_text(
        json.dumps(
            {
                "timestamp": time.time(),
                "data": {
                    "five_hour": {"utilization": 1.0, "resets_at": "2026-09-03T23:29:59+00:00"},
                    "seven_day": None,
                    "per_model": [],
                },
            }
        )
    )

    def fake_fetch(token):
        return ProUsage(five_hour=WindowUsage(77.0, datetime(2026, 9, 3, 23, 29)), seven_day=None, per_model=[])

    monkeypatch.setattr(usage_api, "fetch_live_usage", fake_fetch)

    usage = get_pro_usage(force_refresh=True)
    assert usage.five_hour.utilization_pct == 77.0


def test_failed_live_query_falls_back_to_the_last_known_reset_times(tmp_path, monkeypatch):
    """#analytics: no live answer must not hide when the limits reset."""
    import json
    from datetime import datetime, timedelta, timezone

    from ccc import usage_api

    soon = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    cache = tmp_path / "usage.json"
    cache.write_text(json.dumps({"timestamp": 0, "data": {
        "five_hour": {"utilization": 50, "resets_at": soon},
        "seven_day": {"utilization": 20, "resets_at": past}, "per_model": []}}))
    monkeypatch.setattr(usage_api, "CACHE_PATH", cache)
    monkeypatch.setattr(usage_api, "_read_oauth_token", lambda path=None: "t")
    monkeypatch.setattr(usage_api, "fetch_live_usage", lambda token: None)

    usage = usage_api.get_pro_usage()

    assert usage is not None and usage.five_hour is not None and usage.seven_day is None


def test_a_failed_query_is_not_repeated_at_once(tmp_path, monkeypatch):
    """Offline, every reader of the usage would start its own curl and wait for its timeout."""
    from ccc import usage_api

    monkeypatch.setattr(usage_api, "CACHE_PATH", tmp_path / "usage.json")
    monkeypatch.setattr(usage_api, "_read_oauth_token", lambda path=None: "t")
    asked = []
    answers = [None, None, None]
    monkeypatch.setattr(usage_api, "fetch_live_usage", lambda token: asked.append(token) or answers.pop(0))

    assert usage_api.get_pro_usage() is None and len(asked) == 1
    assert usage_api.get_pro_usage() is None and len(asked) == 1  # held back
    assert usage_api.get_pro_usage(force_refresh=True) is None and len(asked) == 2  # asked for: asks anyway

    monkeypatch.setattr(usage_api, "FAILURE_TTL_SECONDS", 0)  # the wait is over
    answers[:] = [usage_api.ProUsage(five_hour=None, seven_day=None, per_model=[])]
    assert usage_api.get_pro_usage() is not None and len(asked) == 3
    assert tmp_path / "usage.json" not in usage_api._failed_at  # an answer clears it


def test_no_login_is_not_a_failed_query(tmp_path, monkeypatch):
    from ccc import usage_api

    monkeypatch.setattr(usage_api, "CACHE_PATH", tmp_path / "usage.json")
    monkeypatch.setattr(usage_api, "_read_oauth_token", lambda path=None: None)
    assert usage_api.get_pro_usage() is None
    assert tmp_path / "usage.json" not in usage_api._failed_at


def test_every_account_has_its_own_login_and_cache(monkeypatch, tmp_path):
    from ccc import profiles

    monkeypatch.setattr(usage_api, "CACHE_PATH", tmp_path / "usage_cache.json")
    monkeypatch.setattr(usage_api, "CREDENTIALS_PATH", tmp_path / "default" / ".credentials.json")
    profiles.add("work", str(tmp_path / "work"))
    read = []

    def token(path=None):
        read.append(path)
        return "t"

    monkeypatch.setattr(usage_api, "_read_oauth_token", token)
    full = ProUsage(WindowUsage(100.0, datetime(2099, 1, 1, tzinfo=timezone.utc)), None, [])
    monkeypatch.setattr(usage_api, "fetch_live_usage", lambda t: full)

    get_pro_usage(profile="work")
    get_pro_usage()

    assert read == [tmp_path / "work" / ".credentials.json", tmp_path / "default" / ".credentials.json"]
    assert (tmp_path / "usage_cache-work.json").exists() and (tmp_path / "usage_cache.json").exists()
    # An account no longer listed runs as the default one.
    assert usage_api._credentials_path("gone") == tmp_path / "default" / ".credentials.json"


def test_anthropics_limits_credits_and_the_plan_are_read(monkeypatch, tmp_path):
    from ccc.usage_api import _parse_credits, _parse_limits, account_plan

    data = {
        "limits": [
            {"kind": "weekly_all", "percent": 100, "percent_precise": 99.6, "severity": "critical",
             "resets_at": "2026-12-04T12:59:59+00:00", "scope": None, "is_active": True},
            {"kind": "weekly_scoped", "percent": 2, "severity": "normal", "resets_at": "2026-12-04T21:59:59+00:00",
             "scope": {"model": {"id": None, "display_name": "Fable"}}, "is_active": False},
            {"kind": "session", "percent": 0, "resets_at": None, "is_active": False},
        ],
        "spend": {"enabled": False}, "extra_usage": {"is_enabled": False},
    }
    limits = _parse_limits(data)
    assert [(x.kind, x.percent, x.active, x.model) for x in limits] == [
        ("weekly_all", 99.6, True, ""), ("weekly_scoped", 2.0, False, "Fable"), ("session", 0.0, False, "")]
    assert limits[2].resets_at is None
    assert not _parse_credits(data)
    assert _parse_credits({"spend": {"enabled": True}})
    assert not _parse_credits({"extra_usage": {"is_enabled": True, "spend_limit_reached": True}})

    creds = tmp_path / ".credentials.json"
    creds.write_text(json.dumps({"claudeAiOauth": {"accessToken": "secret", "subscriptionType": "max",
                                                   "rateLimitTier": "default_claude_max_20x"}}))
    monkeypatch.setattr(usage_api, "CREDENTIALS_PATH", creds)
    assert account_plan() == {"plan": "max", "tier": "default_claude_max_20x", "plan_name": ""}
    monkeypatch.setattr(usage_api, "CREDENTIALS_PATH", tmp_path / "none.json")
    assert account_plan() == {"plan": "", "tier": "", "plan_name": ""}


def test_plan_name_is_claude_codes_own(monkeypatch, tmp_path):
    """The login says "max" for several plans; Claude Code's ~/.claude.json names
    the plan ("Ultra") — that is what the account is shown as (#375)."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(usage_api, "CREDENTIALS_PATH", None)
    (tmp_path / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"subscriptionType": "max"}}))
    (tmp_path / ".claude.json").write_text(json.dumps(
        {"oauthAccount": {"planDisplayName": "Ultra", "emailAddress": "user@user.abc"}}))
    assert usage_api.account_plan() == {"plan": "max", "tier": "", "plan_name": "Ultra"}
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {}}))
    assert usage_api.plan_name() == ""


def test_the_limits_survive_the_cache(monkeypatch, tmp_path):
    from ccc.usage_api import Limit

    monkeypatch.setattr(usage_api, "CACHE_PATH", tmp_path / "usage_cache.json")
    monkeypatch.setattr(usage_api, "_read_oauth_token", lambda path=None: "t")
    reset = datetime(2099, 1, 1, tzinfo=timezone.utc)
    live = ProUsage(None, None, [], limits=[Limit("weekly_all", 100.0, reset, True, "critical")], credits=True)
    monkeypatch.setattr(usage_api, "fetch_live_usage", lambda t: live)
    get_pro_usage()
    monkeypatch.setattr(usage_api, "fetch_live_usage", lambda t: None)
    assert get_pro_usage() == live  # from the cache
    assert get_pro_usage(force_refresh=True) == live  # the live query failed: the stale cache, limits kept


def test_the_cache_is_replaced_whole_never_half_written(monkeypatch, tmp_path):
    """Written beside the file and moved over it: a reader never sees a part of it, and when writing fails
    the cache that was there stays."""
    import json
    import os

    cache_path = tmp_path / "usage_cache.json"
    usage_api._write_cache(cache_path, {"timestamp": 1.0, "data": {"a": 1}})
    assert json.loads(cache_path.read_text()) == {"timestamp": 1.0, "data": {"a": 1}}
    assert os.listdir(tmp_path) == ["usage_cache.json"]  # nothing left beside it

    seen = []
    real_replace = os.replace

    def replace(src, dst):
        seen.append(json.loads(cache_path.read_text()))  # the old cache, whole, until the very move
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    usage_api._write_cache(cache_path, {"timestamp": 2.0, "data": {"a": 2}})
    assert seen == [{"timestamp": 1.0, "data": {"a": 1}}]
    assert json.loads(cache_path.read_text())["timestamp"] == 2.0

    def failing(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", failing)
    usage_api._write_cache(cache_path, {"timestamp": 3.0, "data": {}})  # never raises
    assert json.loads(cache_path.read_text())["timestamp"] == 2.0
    assert os.listdir(tmp_path) == ["usage_cache.json"]
