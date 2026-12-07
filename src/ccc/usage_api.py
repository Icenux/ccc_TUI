from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ccc.transcript import parse_timestamp

# The default account's login; None = in the folder Claude Code uses (CLAUDE_CONFIG_DIR, else ~/.claude).
CREDENTIALS_PATH: Path | None = None
CACHE_PATH = Path.home() / ".local" / "share" / "ccc" / "usage_cache.json"
CACHE_TTL_SECONDS = 60
# After a query that failed (offline, the endpoint's own rate limit, an expired login) the next one waits this
# long: nothing is cached then, so every reader — each request of the app, each look of the daemon — would
# start its own curl and wait for its timeout.
FAILURE_TTL_SECONDS = 30
_failed_at: dict[Path, float] = {}  # cache path (one per account) -> time.monotonic() of the failed query
USAGE_ENDPOINT = "https://api.anthropic.com/api/oauth/usage"


@dataclass
class WindowUsage:
    utilization_pct: float
    resets_at: datetime


@dataclass
class ModelUsage:
    model: str
    utilization_pct: float
    resets_at: datetime


@dataclass
class Limit:
    """One limit as Anthropic lists it for the account ("limits"): which
    ones exist, which apply now (`active`) and how bad it is (`severity`)
    depends on the plan and can change — ccc reads it, never assumes it."""
    kind: str  # "session", "weekly_all", "weekly_scoped", …
    percent: float
    resets_at: datetime | None
    active: bool
    severity: str = ""
    model: str = ""  # a limit of one model only (scope); "" = all of them


@dataclass
class ProUsage:
    five_hour: WindowUsage | None
    seven_day: WindowUsage | None
    per_model: list[ModelUsage]
    # Anthropic's own list of the account's limits; empty = not given (older answer, old cache).
    limits: list[Limit] = field(default_factory=list)
    # Usage credits cover the account past its plan limits (Anthropic's "spend" / "extra_usage").
    credits: bool = False


# Anthropic's plan or account may additionally expose a weekly limit scoped
# to one specific model (seen as top-level "seven_day_<model>" keys, and/or
# "weekly_scoped" entries in the "limits" array). Only some plans populate
# this — on a plain Pro plan these are typically all null, and only the
# combined five_hour/seven_day windows are meaningful.
KNOWN_MODEL_KEYS = ("opus", "sonnet", "haiku", "fable")


def _credentials_path(profile: str) -> Path | None:
    """Where the login of an account (ccc.profiles) is: the default one's is
    CREDENTIALS_PATH, a named Claude account's is in its own folder. None for
    an agent that is not Claude Code (no Claude usage limits to know)."""
    from ccc import profiles

    default = CREDENTIALS_PATH or profiles.default_config_dir() / ".credentials.json"
    if not profile:
        return default
    named = profiles.get(profile)
    if named is None:
        return default  # no longer listed: it runs as the default account
    return None if named.is_command else named.config_dir / ".credentials.json"


def _cache_path(profile: str) -> Path:
    """Each account has its own limits, so its own cache."""
    return CACHE_PATH if not profile else CACHE_PATH.with_name(f"{CACHE_PATH.stem}-{profile}{CACHE_PATH.suffix}")


def _read_oauth_token(path: Path | None = None) -> str | None:
    try:
        with open(path or _credentials_path("")) as f:  # type: ignore[arg-type]
            creds = json.load(f)
        return creds.get("claudeAiOauth", {}).get("accessToken")
    except (OSError, json.JSONDecodeError, KeyError):
        return None


def parse_window(data: dict | None) -> WindowUsage | None:
    if not data:
        return None
    pct = data.get("utilization")
    resets_at = data.get("resets_at")
    if pct is None or not resets_at:
        return None
    try:
        dt = parse_timestamp(resets_at)
    except ValueError:
        return None
    return WindowUsage(utilization_pct=pct, resets_at=dt)


def _parse_model_usage_from_named_fields(data: dict) -> list[ModelUsage]:
    found = []
    for model in KNOWN_MODEL_KEYS:
        window = parse_window(data.get(f"seven_day_{model}"))
        if window is not None:
            found.append(ModelUsage(model=model.capitalize(), utilization_pct=window.utilization_pct, resets_at=window.resets_at))
    return found


def _parse_model_usage_from_limits(data: dict) -> list[ModelUsage]:
    found = []
    for entry in data.get("limits") or []:
        if not isinstance(entry, dict) or entry.get("kind") != "weekly_scoped":
            continue
        scope = entry.get("scope") or {}
        model_name = (scope.get("model") or {}).get("display_name")
        percent = entry.get("percent")
        resets_at = entry.get("resets_at")
        if not model_name or percent is None or not resets_at:
            continue
        window = parse_window({"utilization": percent, "resets_at": resets_at})
        if window is not None:
            found.append(ModelUsage(model=model_name, utilization_pct=window.utilization_pct, resets_at=window.resets_at))
    return found


def _parse_limits(data: dict) -> list[Limit]:
    found = []
    for entry in data.get("limits") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("kind"), str):
            continue
        percent = entry.get("percent_precise", entry.get("percent"))
        if not isinstance(percent, (int, float)):
            continue
        resets_at = None
        if isinstance(entry.get("resets_at"), str):
            try:
                resets_at = parse_timestamp(entry["resets_at"])
            except ValueError:
                pass
        scope = entry.get("scope") if isinstance(entry.get("scope"), dict) else {}
        model = (scope.get("model") or {}).get("display_name") if isinstance(scope.get("model"), dict) else None
        found.append(Limit(entry["kind"], float(percent), resets_at, entry.get("is_active") is True,
                           str(entry.get("severity") or ""), model or ""))
    return found


def _parse_credits(data: dict) -> bool:
    """Do usage credits carry the account on once a plan limit is reached?"""
    spend = data.get("spend") if isinstance(data.get("spend"), dict) else {}
    extra = data.get("extra_usage") if isinstance(data.get("extra_usage"), dict) else {}
    if extra.get("spend_limit_reached") is True:
        return False
    return spend.get("enabled") is True or extra.get("is_enabled") is True


def _parse_per_model(data: dict) -> list[ModelUsage]:
    by_limits = _parse_model_usage_from_limits(data)
    if by_limits:
        return by_limits
    return _parse_model_usage_from_named_fields(data)


def fetch_live_usage(token: str) -> ProUsage | None:
    """Query the same OAuth usage endpoint Claude Code's own status line
    uses. Token is passed to curl via stdin (--config -), never as a CLI
    arg, so it never appears in `ps` output. Returns None on any failure
    (offline, non-OAuth auth, API error) — never raises."""
    try:
        result = subprocess.run(
            [
                "curl",
                "-s",
                "-f",
                "--config",
                "-",
                "-H",
                "Accept: application/json",
                "-H",
                "Content-Type: application/json",
                "-H",
                "anthropic-beta: oauth-2025-04-20",
                USAGE_ENDPOINT,
            ],
            input=f'header = "Authorization: Bearer {token}"\n',
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            return None
        data = json.loads(result.stdout)
    except (subprocess.TimeoutExpired, json.JSONDecodeError, FileNotFoundError):
        return None

    if not isinstance(data, dict):
        return None
    return ProUsage(
        five_hour=parse_window(data.get("five_hour")),
        seven_day=parse_window(data.get("seven_day")),
        per_model=_parse_per_model(data),
        limits=_parse_limits(data),
        credits=_parse_credits(data),
    )


def _window_to_cache(window: WindowUsage | None) -> dict | None:
    if window is None:
        return None
    return {"utilization": window.utilization_pct, "resets_at": window.resets_at.isoformat()}


def _usage_to_cache(usage: ProUsage) -> dict:
    return {
        "five_hour": _window_to_cache(usage.five_hour),
        "seven_day": _window_to_cache(usage.seven_day),
        "per_model": [
            {"model": m.model, "utilization": m.utilization_pct, "resets_at": m.resets_at.isoformat()}
            for m in usage.per_model
        ],
        "limits": [
            {"kind": x.kind, "percent": x.percent, "resets_at": x.resets_at.isoformat() if x.resets_at else None,
             "is_active": x.active, "severity": x.severity, "model": x.model}
            for x in usage.limits
        ],
        "credits": usage.credits,
    }


def _cache_to_usage(data: dict) -> ProUsage:
    return ProUsage(
        five_hour=parse_window(data.get("five_hour")),
        seven_day=parse_window(data.get("seven_day")),
        per_model=[
            ModelUsage(
                model=m["model"],
                utilization_pct=m["utilization"],
                resets_at=datetime.fromisoformat(m["resets_at"]),
            )
            for m in data.get("per_model", [])
        ],
        limits=[
            Limit(x["kind"], x["percent"], datetime.fromisoformat(x["resets_at"]) if x.get("resets_at") else None,
                  x.get("is_active") is True, x.get("severity", ""), x.get("model", ""))
            for x in data.get("limits", [])
        ],
        credits=data.get("credits") is True,
    )


def _stale_cached_usage(cache_path: Path | None = None) -> ProUsage | None:
    """The last known usage when the live query fails (offline, rate-limited,
    expired login): the reset times in it stay true until they pass, so it's
    better than showing nothing. Windows that already reset are dropped."""
    try:
        with open(cache_path or CACHE_PATH) as f:
            usage = _cache_to_usage(json.load(f)["data"])
    except (OSError, json.JSONDecodeError, KeyError, ValueError, TypeError):
        return None
    now = datetime.now(timezone.utc)
    alive = lambda w: w if w is not None and w.resets_at > now else None  # noqa: E731
    five, seven = alive(usage.five_hour), alive(usage.seven_day)
    per_model = [m for m in usage.per_model if m.resets_at > now]
    limits = [x for x in usage.limits if x.resets_at is not None and x.resets_at > now]
    if five is None and seven is None and not per_model and not limits:
        return None
    return ProUsage(five_hour=five, seven_day=seven, per_model=per_model, limits=limits, credits=usage.credits)


def plan_name(profile: str = "") -> str:
    """The plan's own name as Claude Code shows it (e.g. "Ultra" — the login
    only says "max" for several plans); "" when it doesn't know one. Read
    from the account's ~/.claude.json, which Claude Code refreshes from
    the account; nothing else of that file (its e-mail, …) is taken."""
    from ccc import mcp_servers

    if _credentials_path(profile) is None:
        return ""  # an agent that is not Claude Code
    try:
        with open(mcp_servers.claude_json_path(profile)) as f:
            account = json.load(f).get("oauthAccount") or {}
        name = account.get("planDisplayName")
    except (OSError, TypeError, ValueError, AttributeError):
        return ""
    return name.strip() if isinstance(name, str) else ""


def account_plan(profile: str = "") -> dict:
    """The account's plan as its login says ("pro", "max", … and the rate
    limit tier, e.g. "default_claude_max_20x") and the plan's name where
    Claude Code knows it (plan_name); empty when unknown (no file, an agent
    that is not Claude Code, the login kept in macOS' Keychain). Never the
    tokens."""
    path = _credentials_path(profile)
    try:
        with open(path) as f:  # type: ignore[arg-type]
            oauth = json.load(f).get("claudeAiOauth") or {}
    except (OSError, TypeError, ValueError, AttributeError):
        return {"plan": "", "tier": "", "plan_name": ""}
    text = lambda key: oauth.get(key) if isinstance(oauth.get(key), str) else ""  # noqa: E731
    return {"plan": text("subscriptionType"), "tier": text("rateLimitTier"), "plan_name": plan_name(profile)}


def get_pro_usage(force_refresh: bool = False, profile: str = "") -> ProUsage | None:
    """Current Claude Pro/Max usage-limit status (5-hour and 7-day
    windows) of an account — `profile` "" is the default one, a name one
    of ccc.profiles: every account has its own limits. Cached on disk for
    CACHE_TTL_SECONDS to avoid hammering the API every time the analytics
    screen renders; a failed query is not repeated for FAILURE_TTL_SECONDS
    (force_refresh asks anyway). Returns None when unavailable (API-key auth instead of
    OAuth login, offline, an agent that is not Claude Code, etc.) —
    callers should treat that as "unknown", not an error."""
    credentials = _credentials_path(profile)
    if credentials is None:
        return None
    cache_path = _cache_path(profile if credentials != _credentials_path("") else "")
    if not force_refresh:
        try:
            with open(cache_path) as f:
                cache = json.load(f)
            if time.time() - cache.get("timestamp", 0) < CACHE_TTL_SECONDS:
                return _cache_to_usage(cache["data"])
        except (OSError, json.JSONDecodeError, KeyError):
            pass

        failed = _failed_at.get(cache_path)
        if failed is not None and time.monotonic() - failed < FAILURE_TTL_SECONDS:
            return _stale_cached_usage(cache_path)

    token = _read_oauth_token(credentials)
    usage = fetch_live_usage(token) if token else None
    if usage is None:
        if token:  # without a login nothing was asked: nothing to hold back
            _failed_at[cache_path] = time.monotonic()
        return _stale_cached_usage(cache_path)

    _failed_at.pop(cache_path, None)
    _write_cache(cache_path, {"timestamp": time.time(), "data": _usage_to_cache(usage)})
    return usage


def _write_cache(cache_path: Path, cache: dict) -> None:
    """Written beside the file and moved over it: the daemon, the TUI and the API read this cache while one of
    them writes it, and a half-written file reads as "no cache" (a needless request, or usage unknown)."""
    tmp = cache_path.with_name(f"{cache_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w") as f:
            json.dump(cache, f)
        os.replace(tmp, cache_path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
