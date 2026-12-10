"""Turn the account's usage (usage_api.ProUsage) into "wait until" times
for the daemon. Pure functions, no I/O. Inputs from the usage API are
aware UTC datetimes; `now` and every result are naive local time, like
queues.next_retry_at."""
from __future__ import annotations

from datetime import datetime, timedelta

from ccc.usage_api import ProUsage, WindowUsage

# Margin after the advertised reset before trying again, so the first run
# doesn't race the limit window rolling over.
RESET_BUFFER = timedelta(seconds=30)


def _windows(usage: ProUsage | None) -> list:
    """The limits that apply to the account now, as (utilization_pct,
    resets_at) objects. When Anthropic lists them ("limits") only that list
    counts, and of it only the active ones — which limits exist and apply is
    Anthropic's rule, it differs by plan and may change. Without the list:
    the windows, as before."""
    if usage is None:
        return []
    if usage.limits:
        return [WindowUsage(x.percent, x.resets_at) for x in usage.limits if x.active and x.resets_at is not None]
    found = [w for w in (usage.five_hour, usage.seven_day) if w is not None]
    return found + list(usage.per_model)


def highest_use(usage: ProUsage | None) -> float | None:
    """How full the account's fullest limit that applies now is, in percent; None: unknown."""
    windows = _windows(usage)
    return max(w.utilization_pct for w in windows) if windows else None


def _local(dt: datetime) -> datetime:
    return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt


def next_reset(usage: ProUsage | None, now: datetime) -> datetime | None:
    """When the account's usage next resets — the soonest reset of the limits
    that apply to it now (plus RESET_BUFFER), as Anthropic lists them: a
    5-hour window on one plan, only a weekly one on another. None: unknown."""
    resets = [_local(w.resets_at) + RESET_BUFFER for w in _windows(usage) if w.resets_at is not None]
    resets = [r for r in resets if r > now]
    return min(resets) if resets else None


def exhausted_until(usage: ProUsage | None, now: datetime, threshold: float = 100) -> datetime | None:
    """If any limit window is at or above `threshold` percent (100 = used
    up; lower = the user's reserve), when the last of them resets (plus
    RESET_BUFFER); None when none is, or usage is unknown."""
    if usage is not None and usage.credits and threshold >= 100:
        return None  # usage credits carry the account on past the plan's limits (Anthropic's choice, not ccc's)
    resets = [_local(w.resets_at) + RESET_BUFFER for w in _windows(usage) if w.utilization_pct >= threshold]
    resets = [r for r in resets if r > now]
    return max(resets) if resets else None


def retry_time_after_rate_limit(usage: ProUsage | None, now: datetime) -> datetime | None:
    """After Claude Code reported a usage-limit hit: the reset of the
    busiest window (usage figures can lag slightly behind the 429, so the
    busiest one is taken even below 100%). None if usage is unknown or
    that reset is already past — callers fall back to other heuristics."""
    windows = _windows(usage)
    if not windows:
        return None
    busiest = max(windows, key=lambda w: w.utilization_pct)
    at = _local(busiest.resets_at) + RESET_BUFFER
    return at if at > now else None
