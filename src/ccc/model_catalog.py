"""The Claude models a user can choose (Icenux/ccc_android#131): Anthropic's own list, with their versions, not a
list written into ccc. ccc asks for it (GET /v1/models) with the login of Claude Code's default account — the same
login its usage limits are read with (usage_api) — and keeps it for a day. Offline, or without such a login, the
list read last is used, and before there ever was one, the model families Claude Code's --model knows as aliases.

Used by every place a model is chosen: a new conversation's launch options, the review's model, an agent's model."""
from __future__ import annotations

import json
import logging
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

ENDPOINT = "https://api.anthropic.com/v1/models?limit=1000"
CACHE_PATH = Path.home() / ".local" / "share" / "ccc" / "models_cache.json"
MAX_AGE_SECONDS = 24 * 3600
# A model's id as Anthropic names it (claude-opus-5-5, claude-haiku-4-5-20251001): what --model gets, and safe on a
# command line and in a widget's id.
VALID_ID = re.compile(r"claude-[a-z0-9][a-z0-9-]{0,90}")
# The order of the families in a list; another family Anthropic adds comes after them.
FAMILIES = ("opus", "sonnet", "haiku", "fable")


@dataclass(frozen=True)
class Model:
    id: str  # what --model gets
    name: str  # as Anthropic names it, without "Claude ": "Opus 5.5"


# Before any list was read: the aliases --model knows, each the newest model of its family.
FALLBACK: tuple[Model, ...] = tuple(Model(f, f.capitalize()) for f in FAMILIES)

_lock = threading.Lock()
_refreshing = False


def _family(model_id: str) -> str:
    return next((f for f in FAMILIES if f"-{f}" in f"-{model_id}"), "")


def _rank(model: Model) -> int:
    family = _family(model.id)
    return FAMILIES.index(family) if family else len(FAMILIES)


def parse(data) -> list[Model]:
    """The models of Anthropic's answer, by family and newest first; [] when it isn't one."""
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        return []
    found = []
    for entry in data["data"]:
        if not isinstance(entry, dict):
            continue
        model_id = entry.get("id")
        if not isinstance(model_id, str) or not VALID_ID.fullmatch(model_id):
            continue
        name = entry.get("display_name") if isinstance(entry.get("display_name"), str) else model_id
        name = name.removeprefix("Claude ").strip() or model_id
        found.append((Model(model_id, name), str(entry.get("created_at") or "")))
    found.sort(key=lambda pair: pair[1], reverse=True)  # newest first (ISO dates compare as text)…
    found.sort(key=lambda pair: _rank(pair[0]))  # …within each family (a stable sort keeps that order)
    return [model for model, _created in found]


def _token() -> str | None:
    from ccc import usage_api

    return usage_api._read_oauth_token()


def fetch() -> list[Model] | None:
    """Anthropic's list now; None when it can't be had (offline, no Claude login, an error). The token goes to curl
    through stdin, never on its command line (as usage_api does)."""
    token = _token()
    if not token:
        return None
    try:
        result = subprocess.run(
            ["curl", "-s", "-f", "--config", "-", "-H", "Accept: application/json", "-H", "anthropic-version: 2023-06-01",
             "-H", "anthropic-beta: oauth-2025-04-20", ENDPOINT],
            input=f'header = "Authorization: Bearer {token}"\n', capture_output=True, text=True, timeout=10,
        )
        if result.returncode != 0:
            return None
        models = parse(json.loads(result.stdout))
    except (subprocess.TimeoutExpired, json.JSONDecodeError, FileNotFoundError, OSError):
        return None
    return models or None


def _read_cache() -> tuple[list[Model], float] | None:
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        models = [Model(m["id"], m["name"]) for m in data["models"] if VALID_ID.fullmatch(m["id"])]
        return (models, float(data["fetched_at"])) if models else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _write_cache(models: list[Model]) -> None:
    try:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps({"fetched_at": time.time(), "models": [m.__dict__ for m in models]}), encoding="utf-8")
        tmp.replace(CACHE_PATH)
    except OSError:
        logger.warning("models cache not written", exc_info=True)


def refresh() -> list[Model] | None:
    """Read the list from Anthropic now and keep it; None when it couldn't be read (the kept one stays)."""
    models = fetch()
    if models:
        _write_cache(models)
    return models


def _refresh_in_background() -> None:
    global _refreshing
    with _lock:
        if _refreshing:
            return
        _refreshing = True

    def run():
        global _refreshing
        try:
            refresh()
        finally:
            with _lock:
                _refreshing = False

    threading.Thread(target=run, name="ccc-models", daemon=True).start()


def models() -> list[Model]:
    """The models to offer, never waiting long: the kept list (read again in the background once it is a day old);
    without one, Anthropic is asked now; failing that, the families (FALLBACK)."""
    cached = _read_cache()
    if cached is not None:
        listed, fetched_at = cached
        if time.time() - fetched_at > MAX_AGE_SECONDS:
            _refresh_in_background()
        return listed
    return refresh() or list(FALLBACK)


def is_real(listed: list[Model]) -> bool:
    """Whether `listed` is Anthropic's list (not the families of FALLBACK)."""
    return listed != list(FALLBACK)


def label(model_id: str) -> str:
    """How a model reads for its id: Anthropic's name when known, else made from the id
    ("claude-opus-4-5-20251101" → "Opus 4.5", "opus" → "Opus")."""
    cached = _read_cache()
    for model in (cached[0] if cached else []):
        if model.id == model_id:
            return model.name
    match = re.fullmatch(r"(?:claude-)?([a-z]+)((?:-\d{1,2})*)(?:-\d{8})?(\[1m\])?", model_id)
    if match is None:
        return model_id
    family, version, wide = match.groups()
    text = family.capitalize() + (" " + ".".join(version.strip("-").split("-")) if version else "")
    return text + (" (1M)" if wide else "")
