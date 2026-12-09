"""Events that start workflows (#396, #222) — besides by hand and on a
schedule (ccc.pipelines):

- webhook       a POST to ccc's API, /api/v1/hooks/NAME, with the
                workflow's own token (X-CCC-Token header or ?token=);
                {{event.body}} is what was sent.
- poll          an address checked every few minutes: each new item of the
                JSON list it answers starts a run ({{event.item}}).
- github /      the same for a repository's new issues or pull requests
  forgejo       (a token from your secrets for private ones).
- file          a file or folder that changed ({{event.changed}}).
- conversation  a task of a conversation (or of any) that ended.
- workflow      a run of another workflow that ended.
- ccc           something ccc itself did (#415, ccc.ccc_events): a
                conversation created / archived / deleted, an approval
                that waits, a usage limit hit or reset, a failed task, a
                worktree created or removed, a shell tile's agent state,
                a notification, the daemon started or updated —
                {{event.…}} is what the event says of it.

The first look at a source only remembers what is there: what existed
before you turned the workflow on doesn't start runs. Only workflows that
are on (Space / `ccc workflow enable`) watch their events. What each
trigger last saw is kept in the database (pipeline_trigger_state)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets as token_maker
from datetime import datetime, timedelta
from pathlib import Path

from ccc import pipeline_secrets, pipelines
from ccc.i18n import _
from ccc.models import PipelineRun, PipelineStatus

logger = logging.getLogger(__name__)

WATCHED = ("poll", "github", "forgejo", "file", "conversation", "workflow", "ccc")
SEEN_KEEP = 500  # ids of items a poll remembers
FIRE_AT_ONCE = 20  # runs one check may start (a flood of new items waits for the next check)
FILES_MAX = 5000  # files of a watched folder that are compared
WEBHOOK_BODY_MAX = 1024 * 1024
CCC_STALE = timedelta(minutes=10)  # an event of ccc older than this starts nothing
_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


# --- definitions ---------------------------------------------------------------------------------


def validate_trigger(raw: dict, own_name: str) -> dict:
    """A clean event trigger, or ValueError (validate() in ccc.pipelines calls this for the event types)."""
    kind = raw["type"]
    where = _("trigger “{type}”").format(type=kind)
    clean = {"type": kind}
    if kind in ("poll", "github", "forgejo"):
        clean["every"] = pipelines._int(raw, "every", where, 1, 1440, 5)
    if kind == "poll":
        clean["url"] = pipelines._str(raw, "url", where, required=True)
        clean["headers"] = pipelines._str_map(raw, "headers", where)
        clean["items"] = pipelines._str(raw, "items", where)
        clean["key"] = pipelines._str(raw, "key", where, default="id") or "id"
    elif kind in ("github", "forgejo"):
        repo = pipelines._str(raw, "repo", where, required=True)
        if not _REPO.match(repo):
            raise ValueError(_("{where}: “repo” is owner/name.").format(where=where))
        clean["repo"] = repo
        what = raw.get("what", "issues")
        if what not in ("issues", "pulls"):
            raise ValueError(_("{where}: “what” is issues or pulls.").format(where=where))
        clean["what"] = what
        clean["token_secret"] = pipelines._str(raw, "token_secret", where)
        if kind == "forgejo":
            server = pipelines._str(raw, "server", where, required=True).rstrip("/")
            if not server.startswith(("http://", "https://")):
                raise ValueError(_("{where}: “server” is the server's address, https://…").format(where=where))
            clean["server"] = server
    elif kind == "file":
        clean["path"] = pipelines._str(raw, "path", where, required=True)
        clean["every"] = pipelines._int(raw, "every", where, 10, 86400, 60)
    elif kind == "conversation":
        clean["conversation"] = pipelines._str(raw, "conversation", where)
        on = raw.get("on", "done")
        if on not in ("done", "error", "any"):
            raise ValueError(_("{where}: “on” is done, error or any.").format(where=where))
        clean["on"] = on
    elif kind == "workflow":
        name = pipelines.valid_name(raw.get("workflow"))
        if name == own_name:
            raise ValueError(_("A workflow can't start itself when it ends."))
        clean["workflow"] = name
        on = raw.get("on", "succeeded")
        if on not in ("succeeded", "failed", "any"):
            raise ValueError(_("{where}: “on” is succeeded, failed or any.").format(where=where))
        clean["on"] = on
    elif kind == "ccc":
        from ccc import ccc_events

        on = raw.get("on")
        names = [on] if isinstance(on, str) else on
        if not isinstance(names, list) or not names or not all(isinstance(n, str) and ccc_events.valid_on(n.strip())
                                                                for n in names):
            raise ValueError(_("{where}: “on” is one of {events} (or a list of them; “conversation.*” for a "
                               "group).").format(where=where, events=", ".join(ccc_events.EVENTS)))
        clean["on"] = [n.strip() for n in names]
        for key in ("conversation", "folder", "board"):
            clean[key] = pipelines._str(raw, key, where)
    return clean


def describe(trigger: dict) -> str:
    kind = trigger["type"]
    if kind == "webhook":
        return _("webhook")
    if kind == "poll":
        return _("new items at {url}").format(url=trigger["url"])
    if kind in ("github", "forgejo"):
        what = _("issues") if trigger["what"] == "issues" else _("pull requests")
        return _("new {what} in {repo}").format(what=what, repo=trigger["repo"])
    if kind == "file":
        return _("a change of {path}").format(path=trigger["path"])
    if kind == "conversation":
        return _("a task of {conversation} ended ({on})").format(
            conversation=trigger["conversation"] or _("any conversation"), on=trigger["on"])
    if kind == "workflow":
        return _("a run of {workflow} ended ({on})").format(workflow=trigger["workflow"], on=trigger["on"])
    if kind == "ccc":
        limits = [f"{key} {trigger[key]}" for key in ("conversation", "folder", "board") if trigger.get(key)]
        return _("ccc: {events}").format(events=", ".join(trigger["on"])) + (
            f" ({', '.join(limits)})" if limits else "")
    return kind


# --- webhooks ------------------------------------------------------------------------------------


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_webhook_token(storage, name: str) -> str:
    """A new token for the workflow's webhook (the old one stops working). Only its hash is kept: show it now."""
    pipeline = storage.find_pipeline(name)
    if pipeline is None:
        raise ValueError(_("No workflow “{name}”.").format(name=name))
    if not any(t["type"] == "webhook" for t in pipeline.definition["triggers"]):
        raise ValueError(_("The workflow has no webhook trigger — add {\"type\": \"webhook\"} first."))
    token = token_maker.token_urlsafe(32)
    storage.set_trigger_state(name, -1, {"webhook_hash": _hash(token), "made": datetime.now().isoformat()})
    return token


def has_webhook_token(storage, name: str) -> bool:
    return bool(storage.get_trigger_state(name, -1).get("webhook_hash"))


class WebhookRefused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def webhook_run(storage, name: str, token: str, body: bytes, headers: dict[str, str],
                query: dict[str, str]) -> PipelineRun:
    """Start a run for a webhook call — when the workflow is on, has a webhook and the token is its own."""
    pipeline = storage.find_pipeline(name)
    expected = storage.get_trigger_state(name, -1).get("webhook_hash", "") if pipeline else ""
    if pipeline is None or not expected or not any(t["type"] == "webhook" for t in pipeline.definition["triggers"]):
        raise WebhookRefused(404, _("No webhook “{name}”.").format(name=name))
    if not token or not hmac.compare_digest(_hash(token), expected):
        raise WebhookRefused(403, _("Wrong webhook token."))
    if not pipeline.enabled:
        raise WebhookRefused(409, _("The workflow is off."))
    if len(body) > WEBHOOK_BODY_MAX:
        raise WebhookRefused(413, _("The body is bigger than {n} MB.").format(n=WEBHOOK_BODY_MAX // (1024 * 1024)))
    text = body.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text) if text.strip() else None
    except ValueError:
        parsed = text
    values = {k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
              for k, v in (parsed.items() if isinstance(parsed, dict) else ())
              if k in pipeline.definition["inputs"]}
    kept = {k.lower(): v for k, v in headers.items() if k.lower() not in ("authorization", "x-ccc-token", "cookie")}
    query = {k: v for k, v in query.items() if k != "token"}
    return pipelines.start(storage, name, values, trigger="webhook",
                           event={"body": parsed, "headers": kept, "query": query})


# --- watching ------------------------------------------------------------------------------------


def _source(trigger: dict) -> tuple[str, dict[str, str], str, str]:
    """(url, headers, path to the list in the answer, key of an item) of a poll / github / forgejo trigger."""
    if trigger["type"] == "poll":
        return trigger["url"], dict(trigger["headers"]), trigger["items"], trigger["key"]
    token = pipeline_secrets.load().get(trigger["token_secret"], "") if trigger["token_secret"] else ""
    if trigger["type"] == "github":
        url = f"https://api.github.com/repos/{trigger['repo']}/{trigger['what']}?state=open&sort=created" \
              "&direction=desc&per_page=50"
        headers = {"Accept": "application/vnd.github+json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return url, headers, "", "id"
    kind = "pulls" if trigger["what"] == "pulls" else "issues"
    url = f"{trigger['server']}/api/v1/repos/{trigger['repo']}/issues?state=open&type={kind}&limit=50"
    return url, ({"Authorization": f"token {token}"} if token else {}), "", "id"


def _fill_secrets(text: str) -> str:
    values = pipeline_secrets.load()
    return re.sub(r"\{\{\s*secrets\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", lambda m: values.get(m.group(1), ""), text)


def check_poll(trigger: dict, state: dict) -> tuple[list[dict], dict]:
    """(events for the new items, the state to keep). Blocking: called in a thread."""
    url, headers, items_path, key = _source(trigger)
    url = _fill_secrets(url)
    headers = {k: _fill_secrets(v) for k, v in headers.items()}
    status, _headers, raw = pipelines._http_request("GET", url, {"User-Agent": "ccc-workflow", **headers}, None, 60)
    if status >= 400:
        raise pipelines.NodeError(_("HTTP {status}: {body}").format(status=status, body=raw[:300].decode(
            "utf-8", errors="replace")))
    data = json.loads(raw.decode("utf-8", errors="replace"))
    for part in [p for p in items_path.split(".") if p]:
        data = data[int(part)] if isinstance(data, list) else data[part]
    if not isinstance(data, list):
        raise pipelines.NodeError(_("The answer isn't a list of items."))
    if trigger["type"] == "github" and trigger["what"] == "issues":
        data = [item for item in data if not (isinstance(item, dict) and "pull_request" in item)]
    ids = [str(item.get(key)) if isinstance(item, dict) else json.dumps(item) for item in data]
    seen = state.get("seen")
    if seen is None:  # the first look: what's there now is not news
        return [], {**state, "seen": ids[:SEEN_KEEP]}
    known = set(seen)
    new = [(i, item) for i, item in zip(ids, data) if i not in known]
    new.reverse()  # oldest first
    fired = new[:FIRE_AT_ONCE]
    remember = [i for i, _item in fired] + seen
    return [{"item": item} for _i, item in fired], {**state, "seen": remember[:SEEN_KEEP]}


def _signature(path: Path) -> dict[str, list]:
    if path.is_file():
        st = path.stat()
        return {".": [st.st_mtime_ns, st.st_size]}
    found = {}
    if path.is_dir():
        for root, dirs, files in os.walk(path):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for name in sorted(files):
                full = Path(root) / name
                try:
                    st = full.stat()
                except OSError:
                    continue
                found[str(full.relative_to(path))] = [st.st_mtime_ns, st.st_size]
                if len(found) >= FILES_MAX:
                    return found
    return found


def check_file(trigger: dict, state: dict) -> tuple[list[dict], dict]:
    path = Path(trigger["path"]).expanduser()
    now = _signature(path)
    before = state.get("files")
    if before is None:
        return [], {**state, "files": now}
    changed = sorted(k for k in set(now) | set(before) if now.get(k) != before.get(k))
    if not changed:
        return [], state
    return [{"path": str(path), "changed": changed[:100]}], {**state, "files": now}


def check_conversation(storage, trigger: dict, state: dict) -> tuple[list[dict], dict]:
    last = state.get("last_run")
    newest = storage.last_task_run_id()
    if last is None:
        return [], {**state, "last_run": newest}
    events = []
    queues = {q.id: q for q in storage.list_queues()}
    for run in storage.task_runs_after_all(last):
        queue = queues.get(run.queue_id)
        name = queue.name if queue else str(run.queue_id)
        wanted = trigger["conversation"]
        if wanted and wanted not in (name, str(run.queue_id)):
            continue
        ok = run.status.value == "success"
        if trigger["on"] == "done" and not ok or trigger["on"] == "error" and ok:
            continue
        events.append({"conversation": name, "conversation_id": run.queue_id, "status": run.status.value,
                       "prompt": run.prompt_text, "text": run.result_text or run.error_text or ""})
    return events[:FIRE_AT_ONCE], {**state, "last_run": newest}


def check_workflow(storage, trigger: dict, state: dict) -> tuple[list[dict], dict]:
    runs = storage.list_pipeline_runs(trigger["workflow"], statuses=pipelines.FINISHED, limit=50)
    newest = max((r.id for r in runs), default=0)
    last = state.get("last_run")
    if last is None:
        return [], {**state, "last_run": newest}
    events = []
    for run in sorted((r for r in runs if r.id > last), key=lambda r: r.id):
        ok = run.status == PipelineStatus.SUCCEEDED
        if trigger["on"] == "succeeded" and not ok or trigger["on"] == "failed" and ok:
            continue
        events.append({"workflow": run.pipeline, "run": run.id, "status": run.status.value, "error": run.error})
    return events[:FIRE_AT_ONCE], {**state, "last_run": max(newest, last)}


def _ccc_match(trigger: dict, event: dict) -> bool:
    """Does an event of ccc (its name and data) pass the trigger's `on` and filters?"""
    from ccc import ccc_events

    if not ccc_events.matches(trigger["on"], event["name"]):
        return False
    data = event["data"]
    wanted = trigger.get("conversation")
    if wanted and wanted not in (str(data.get("conversation", "")), str(data.get("conversation_id", ""))):
        return False
    wanted = trigger.get("board")
    if wanted and wanted not in (str(data.get("board", "")), str(data.get("board_id", ""))):
        return False
    wanted = trigger.get("folder")
    if wanted:
        folder = data.get("folder") or data.get("path") or ""
        top = str(Path(wanted).expanduser()).rstrip("/")
        if not folder or not (folder == top or folder.startswith(top + "/")):
            return False
    return True


def check_ccc(storage, name: str, trigger: dict, state: dict, now: datetime) -> tuple[list[dict], dict]:
    """New events of ccc for this workflow — never one its own runs led to (the chain), no chain deeper than
    pipelines.MAX_DEPTH, and at most ccc_events.PER_MINUTE runs a minute."""
    from ccc import ccc_events

    last = state.get("last_event")
    if last is None:
        return [], {**state, "last_event": storage.last_ccc_event_id()}
    minute = now.strftime("%Y-%m-%dT%H:%M")
    fired = state.get("fired", 0) if state.get("minute") == minute else 0
    events = []
    for event in storage.ccc_events_after(last):
        last = event["id"]
        chain = [n for n in event["chain"] if isinstance(n, str)]
        if not _ccc_match(trigger, event):
            continue
        if datetime.fromisoformat(event["at"]) < now - CCC_STALE:
            continue  # kept while the workflow was off (or the daemon down): that moment is gone
        if name in chain:
            logger.info("workflow %s: %s skipped — it comes from the workflow's own run", name, event["name"])
            continue
        if len(chain) >= pipelines.MAX_DEPTH:
            logger.warning("workflow %s: %s skipped — workflows led to each other deeper than %d", name,
                           event["name"], pipelines.MAX_DEPTH)
            continue
        if fired >= ccc_events.PER_MINUTE:
            logger.warning("workflow %s: %s skipped — more than %d runs from ccc's events this minute", name,
                           event["name"], ccc_events.PER_MINUTE)
            continue
        fired += 1
        data = dict(event["data"])
        if event["name"] == "conversation.created" and "parent_id" not in data:
            queue = storage.find_queue(data.get("conversation_id"))
            data["parent_id"] = getattr(queue, "parent_id", None) if queue else None
        events.append({**data, "on": event["name"], "at": event["at"], "chain": chain})
    return events, {**state, "last_event": last, "minute": minute, "fired": fired}


async def fire(storage, now: datetime | None = None) -> list[PipelineRun]:
    """Look at every watched source that's due and start a run per event. A source that can't be read is
    logged and tried again at its next time."""
    now = now or datetime.now()
    started = []
    for pipeline in storage.list_pipelines():
        if not pipeline.enabled:
            continue
        for index, trigger in enumerate(pipeline.definition["triggers"]):
            kind = trigger["type"]
            if kind not in WATCHED:
                continue
            state = storage.get_trigger_state(pipeline.name, index)
            if state.get("type") != kind:  # a new trigger at this place: start over
                state = {"type": kind}
            due = state.get("next_check")
            if due and datetime.fromisoformat(due) > now:
                continue
            try:
                if kind in ("poll", "github", "forgejo"):
                    events, state = await asyncio.to_thread(check_poll, trigger, state)
                elif kind == "file":
                    events, state = await asyncio.to_thread(check_file, trigger, state)
                elif kind == "conversation":
                    events, state = check_conversation(storage, trigger, state)
                elif kind == "ccc":
                    events, state = check_ccc(storage, pipeline.name, trigger, state, now)
                else:
                    events, state = check_workflow(storage, trigger, state)
                state.pop("error", None)
            except Exception as exc:  # noqa: BLE001 - a source that's down must not stop the others
                logger.warning("workflow %s: trigger %d (%s) failed: %s", pipeline.name, index, kind, exc)
                events, state = [], {**state, "error": str(exc)[:300]}
            if kind in ("poll", "github", "forgejo"):
                state["next_check"] = (now + timedelta(minutes=trigger["every"])).isoformat()
            elif kind == "file":
                state["next_check"] = (now + timedelta(seconds=trigger["every"])).isoformat()
            storage.set_trigger_state(pipeline.name, index, state)
            for event in events:
                started.append(pipelines.start(storage, pipeline.name, trigger=kind, event=event))
    return started
