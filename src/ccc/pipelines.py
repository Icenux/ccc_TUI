"""Workflows (#222; the Workflow tab, `ccc workflow`): small automations
of your own — a graph of nodes that ccc's daemon runs when you start it
or on a schedule. Not tied to a conversation, nor to Claude Code: a node
may ask Claude (or any agent of a command profile, ccc.backends), run a
shell command, call an HTTP API, decide, merge branches or notify you.
(The multi-agent chain of one conversation is something else: Hooks,
ccc.workflows.)

A definition is JSON (validate()):

    {"name": "digest", "title": "Morning digest",
     "inputs": {"topic": {"default": "ccc"}},
     "triggers": [{"type": "manual"}, {"type": "schedule", "cron": "0 7 * * 1-5"}],
     "nodes": [
       {"id": "issues", "type": "http", "url": "https://api.github.com/repos/{{input.repo}}/issues",
        "headers": {"Authorization": "Bearer {{secrets.GITHUB_TOKEN}}"}},
       {"id": "sum", "type": "ai", "after": ["issues"], "model": "sonnet",
        "prompt": "Summarise these issues:\\n{{issues.body}}"},
       {"id": "tell", "type": "notify", "after": ["sum"], "text": "{{sum.text}}"}]}

- Every node gives back a JSON object (OUTPUTS says what's in it); a
  later node uses it as {{node.field}} (deeper: {{node.json.items.0.title}}),
  the run's inputs as {{input.name}}, secrets (ccc.pipeline_secrets) as
  {{secrets.NAME}}. `| quote` quotes a value for the shell, `| json`
  writes it as JSON.
- "after" lists the nodes a node waits for; without it a node starts at
  once. Nodes whose waits are met run in parallel. After an "if" node,
  "id.true" / "id.false" picks a branch: a node on the branch not taken
  is skipped, and so is everything that waits for it — except a "merge",
  which runs once everything it waits for has ended, with what ran.
- A node may set timeout (seconds), retries (and retry_delay) and
  continue_on_error (its error becomes its output, {"error": "…"}, and
  the run goes on). Otherwise a failed node ends the run as failed.
- AI nodes run with full permissions — they may change files and run
  commands (Claude Code's bypassPermissions) — in their folder (default:
  your home).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shlex
import urllib.error
import urllib.request
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path

from ccc import pipeline_secrets
from ccc.cron import Cron
from ccc.i18n import N_, _
from ccc.models import PipelineRun, PipelineStatus, RunStatus
from ccc.notify import CAT_RESULTS
from ccc.redact import redact

logger = logging.getLogger(__name__)

KINDS = ("ai", "shell", "http", "if", "merge", "notify", "approval", "conversation", "workflow", "wait", "forge",
         "file", "loop", "set")
KIND_LABELS = {"ai": N_("AI"), "shell": N_("shell"), "http": N_("HTTP"), "if": N_("if"), "merge": N_("merge"),
               "notify": N_("notify"), "approval": N_("approval"), "conversation": N_("conversation"),
               "workflow": N_("workflow"), "wait": N_("wait"), "forge": N_("GitHub / Forgejo"), "file": N_("file"),
               "loop": N_("loop"), "set": N_("set values")}
OUTPUTS = {
    "ai": ("text", "json"),
    "shell": ("stdout", "stderr", "exit_code"),
    "http": ("status", "headers", "body", "json"),
    "if": ("result", "value"),
    "merge": ("inputs",),
    "notify": ("sent",),
    "approval": ("approved", "note"),
    "conversation": ("status", "text", "conversation"),
    "workflow": ("run", "status", "outputs"),
    "wait": ("waited",),
    "forge": ("status", "json", "url"),
    "file": ("content", "size", "path", "bytes", "files"),
    "loop": ("results", "count"),
    "set": (),
}
FORGE_ACTIONS = ("comment", "create_issue", "close_issue", "add_labels", "create_pr")
FILE_ACTIONS = ("read", "write", "append", "list")
FILE_MAX_BYTES = 5 * 1024 * 1024
LOOP_MAX_ITEMS = 1000
TRIGGER_TYPES = ("manual", "schedule", "webhook", "poll", "github", "forgejo", "file", "conversation", "workflow",
                 "ccc")
TRIGGER_LABELS = {"manual": N_("manually"), "schedule": N_("on schedule"), "webhook": N_("webhook"),
                  "poll": N_("new item"), "github": N_("GitHub"), "forgejo": N_("Forgejo"), "file": N_("file changed"),
                  "conversation": N_("conversation"), "workflow": N_("after a workflow"),
                  "ccc": N_("ccc event")}
NODE_STATUS_LABELS = {"running": N_("running…"), "done": N_("done"), "skipped": N_("skipped"), "error": N_("error"),
                      "reused": N_("taken over"), "waiting": N_("waits for you"), "approved": N_("approved"),
                      "rejected": N_("rejected")}
OPS = ("equals", "not_equals", "contains", "not_contains", "matches", "gt", "lt", "gte", "lte", "empty", "not_empty",
       "true")
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD")
DEFAULT_TIMEOUTS = {"ai": 3600, "shell": 600, "http": 60, "if": 10, "merge": 10, "notify": 60, "approval": 86400,
                    "conversation": 6 * 3600, "workflow": 6 * 3600, "wait": 86400, "forge": 60, "file": 30,
                    "loop": 6 * 3600, "set": 10}
MAX_TIMEOUT = 7 * 24 * 3600
MAX_DEPTH = 5  # a workflow node runs another workflow: at most this deep
MAX_RETRIES = 5
MAX_NODES = 100
MAX_CONCURRENCY = 10
EXPORT_SUFFIX = ".ccc-workflow.json"
# What a run keeps of one output (stdout, a response body, Claude's answer): the database stays small.
STORED_OUTPUT_CHARS = 64_000
HTTP_MAX_BYTES = 5 * 1024 * 1024
FINISHED = (PipelineStatus.SUCCEEDED, PipelineStatus.FAILED, PipelineStatus.STOPPED)
ACTIVE = (PipelineStatus.QUEUED, PipelineStatus.RUNNING, PipelineStatus.STOPPING)
STATUS_LABELS = {
    PipelineStatus.QUEUED: N_("queued"), PipelineStatus.RUNNING: N_("running"),
    PipelineStatus.SUCCEEDED: N_("succeeded"), PipelineStatus.FAILED: N_("failed"),
    PipelineStatus.STOPPING: N_("stopping"), PipelineStatus.STOPPED: N_("stopped"),
}

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_NODE_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,39}$")
_RESERVED_IDS = {"input", "secrets", "run", "event", "item", "index"}
_CLOCK = re.compile(r"^([01]?\d|2[0-3]):[0-5]\d$")
_MODEL = re.compile(r"^[A-Za-z0-9._\[\]-]{1,60}$")
_TEMPLATE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+)*)\s*(?:\|\s*(quote|json)\s*)?\}\}")


class NodeError(Exception):
    """A node failed; the message says why, for the run's history."""


# --- definitions ---------------------------------------------------------------------------------


def valid_name(name) -> str:
    if not isinstance(name, str) or not _NAME.match(name):
        raise ValueError(_("A workflow's name is letters, digits, . _ - (at most 64, not starting with . _ -): {name}")
                         .format(name=name))
    return name


def _str(node: dict, key: str, where: str, required: bool = False, default: str = "") -> str:
    value = node.get(key, default)
    if not isinstance(value, str):
        raise ValueError(_("{where}: “{key}” must be a text.").format(where=where, key=key))
    if required and not value.strip():
        raise ValueError(_("{where}: “{key}” can't be empty.").format(where=where, key=key))
    if any(ord(c) < 32 and c not in "\n\t" for c in value):
        raise ValueError(_("{where}: “{key}” has control characters.").format(where=where, key=key))
    return value


def _int(node: dict, key: str, where: str, low: int, high: int, default: int) -> int:
    value = node.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(_("{where}: “{key}” must be a whole number {low}–{high}.").format(
            where=where, key=key, low=low, high=high))
    return value


def _bool(node: dict, key: str, where: str) -> bool:
    value = node.get(key, False)
    if not isinstance(value, bool):
        raise ValueError(_("{where}: “{key}” must be true or false.").format(where=where, key=key))
    return value


def _str_map(node: dict, key: str, where: str) -> dict[str, str]:
    value = node.get(key, {})
    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
        raise ValueError(_("{where}: “{key}” must map names to texts.").format(where=where, key=key))
    return dict(value)


def _node(raw, index: int) -> dict:
    where = _("node {n}").format(n=index + 1)
    if not isinstance(raw, dict):
        raise ValueError(_("{where}: a node is an object.").format(where=where))
    node_id = raw.get("id")
    if not isinstance(node_id, str) or not _NODE_ID.match(node_id) or node_id in _RESERVED_IDS:
        raise ValueError(_("{where}: “id” is letters, digits, _ - (at most 40, not input / secrets / run).")
                         .format(where=where))
    where = _("node “{id}”").format(id=node_id)
    kind = raw.get("type")
    if kind not in KINDS:
        raise ValueError(_("{where}: “type” is one of {kinds}.").format(where=where, kinds=", ".join(KINDS)))
    after = raw.get("after", [])
    if isinstance(after, str):
        after = [after]
    if not isinstance(after, list) or not all(isinstance(a, str) and a for a in after):
        raise ValueError(_("{where}: “after” is a list of node ids.").format(where=where))
    node = {"id": node_id, "type": kind, "after": list(dict.fromkeys(after)),
            "timeout": _int(raw, "timeout", where, 1, MAX_TIMEOUT, DEFAULT_TIMEOUTS[kind]),
            "retries": _int(raw, "retries", where, 0, MAX_RETRIES, 0),
            "retry_delay": _int(raw, "retry_delay", where, 0, 3600, 10),
            "continue_on_error": _bool(raw, "continue_on_error", where)}
    if "title" in raw:
        node["title"] = _str(raw, "title", where)
    if kind == "ai":
        node["prompt"] = _str(raw, "prompt", where, required=True)
        node["agent"] = _str(raw, "agent", where)
        model = _str(raw, "model", where)
        if model and not _MODEL.match(model):
            raise ValueError(_("{where}: “model” is a model name such as opus or sonnet.").format(where=where))
        node["model"] = model
        node["folder"] = _str(raw, "folder", where)
        node["json"] = _bool(raw, "json", where)
    elif kind == "shell":
        node["command"] = _str(raw, "command", where, required=True)
        node["folder"] = _str(raw, "folder", where)
        node["env"] = _str_map(raw, "env", where)
        node["allow_failure"] = _bool(raw, "allow_failure", where)
    elif kind == "http":
        node["url"] = _str(raw, "url", where, required=True)
        method = raw.get("method", "GET")
        if not isinstance(method, str) or method.upper() not in HTTP_METHODS:
            raise ValueError(_("{where}: “method” is one of {methods}.").format(where=where,
                                                                              methods=", ".join(HTTP_METHODS)))
        node["method"] = method.upper()
        node["headers"] = _str_map(raw, "headers", where)
        body = raw.get("body")
        if body is not None and not isinstance(body, (str, dict, list)):
            raise ValueError(_("{where}: “body” is a text or JSON.").format(where=where))
        if body is not None:
            node["body"] = body
        node["allow_failure"] = _bool(raw, "allow_failure", where)
    elif kind == "if":
        node["value"] = _str(raw, "value", where, required=True)
        op = raw.get("op", "true")
        if op not in OPS:
            raise ValueError(_("{where}: “op” is one of {ops}.").format(where=where, ops=", ".join(OPS)))
        node["op"] = op
        node["arg"] = _str(raw, "arg", where)
        if op == "matches":
            try:
                re.compile(node["arg"])
            except re.error as exc:
                raise ValueError(_("{where}: “arg” isn't a regular expression ({error}).").format(
                    where=where, error=exc)) from None
    elif kind in ("notify", "approval"):
        node["text"] = _str(raw, "text", where, required=True)
    elif kind == "conversation":
        node["conversation"] = _str(raw, "conversation", where, required=True)
        node["prompt"] = _str(raw, "prompt", where, required=True)
    elif kind == "workflow":
        node["workflow"] = valid_name(raw.get("workflow"))
        node["inputs"] = _str_map(raw, "inputs", where)
    elif kind == "wait":
        node["seconds"] = _int(raw, "seconds", where, 0, MAX_TIMEOUT, 0)
        node["until"] = _str(raw, "until", where)
        if node["until"] and not _CLOCK.match(node["until"]):
            raise ValueError(_("{where}: “until” is a time, HH:MM.").format(where=where))
        if not node["seconds"] and not node["until"]:
            raise ValueError(_("{where}: give “seconds” or “until”.").format(where=where))
    elif kind == "forge":
        platform = raw.get("platform", "github")
        if platform not in ("github", "forgejo"):
            raise ValueError(_("{where}: “platform” is github or forgejo.").format(where=where))
        node["platform"] = platform
        node["server"] = _str(raw, "server", where, required=platform == "forgejo").rstrip("/")
        node["repo"] = _str(raw, "repo", where, required=True)
        action = raw.get("action")
        if action not in FORGE_ACTIONS:
            raise ValueError(_("{where}: “action” is one of {actions}.").format(where=where,
                                                                              actions=", ".join(FORGE_ACTIONS)))
        node["action"] = action
        for key in ("number", "title", "body", "labels", "head", "base", "token_secret"):
            node[key] = str(raw[key]) if isinstance(raw.get(key), int) and key == "number" else _str(raw, key, where)
        needs = {"comment": ("number", "body"), "close_issue": ("number",), "add_labels": ("number", "labels"),
                 "create_issue": ("title",), "create_pr": ("title", "head", "base")}[action]
        missing = [k for k in needs if not node[k].strip()]
        if missing:
            raise ValueError(_("{where}: {action} needs {keys}.").format(where=where, action=action,
                                                                        keys=", ".join(missing)))
    elif kind == "file":
        action = raw.get("action", "read")
        if action not in FILE_ACTIONS:
            raise ValueError(_("{where}: “action” is one of {actions}.").format(where=where,
                                                                              actions=", ".join(FILE_ACTIONS)))
        node["action"] = action
        node["path"] = _str(raw, "path", where, required=True)
        node["content"] = _str(raw, "content", where)
    elif kind == "loop":
        node["items"] = _str(raw, "items", where, required=True)
        inner = raw.get("node")
        if not isinstance(inner, dict):
            raise ValueError(_("{where}: “node” is the node run for each item.").format(where=where))
        clean_inner = _node({**inner, "id": f"{node_id}_each", "after": []}, index)
        if clean_inner["type"] in ("loop", "merge"):
            raise ValueError(_("{where}: a loop runs one node of another type for each item.").format(where=where))
        clean_inner.pop("after")
        clean_inner.pop("id")
        node["node"] = clean_inner
        node["concurrency"] = _int(raw, "concurrency", where, 1, MAX_CONCURRENCY, 1)
    elif kind == "set":
        node["values"] = _str_map(raw, "values", where)
        if not node["values"]:
            raise ValueError(_("{where}: “values” maps names to what they are.").format(where=where))
    return node


def _split_ref(ref: str) -> tuple[str, str | None]:
    """"node" → ("node", None); "check.true" → ("check", "true")."""
    if ref.endswith((".true", ".false")):
        base, _dot, branch = ref.rpartition(".")
        return base, branch
    return ref, None


def _check_graph(nodes: list[dict]) -> list[str]:
    """Every "after" names an earlier-or-later node that exists, branches only of "if" nodes, no cycle.
    Returns the ids in an order where each comes after what it waits for."""
    by_id = {n["id"]: n for n in nodes}
    for node in nodes:
        for ref in node["after"]:
            base, branch = _split_ref(ref)
            if base not in by_id:
                raise ValueError(_("node “{id}” waits for “{ref}”, which isn't a node.").format(id=node["id"], ref=ref))
            if branch and by_id[base]["type"] != "if":
                raise ValueError(_("node “{id}”: only an “if” node has .true / .false branches ({ref}).").format(
                    id=node["id"], ref=ref))
            if base == node["id"]:
                raise ValueError(_("node “{id}” waits for itself.").format(id=node["id"]))
    order, state = [], {}

    def visit(node_id: str, path: list[str]) -> None:
        if state.get(node_id) == "done":
            return
        if state.get(node_id) == "visiting":
            raise ValueError(_("The nodes wait for each other in a circle: {path}.").format(
                path=" → ".join([*path, node_id])))
        state[node_id] = "visiting"
        for ref in by_id[node_id]["after"]:
            visit(_split_ref(ref)[0], [*path, node_id])
        state[node_id] = "done"
        order.append(node_id)

    for node in nodes:
        visit(node["id"], [])
    return order


def _references(definition: dict) -> None:
    """{{x.y}} in a node names the run's input, a secret, the run, or a node it (indirectly) waits for —
    otherwise it would always be empty when the node runs."""
    nodes = {n["id"]: n for n in definition["nodes"]}

    def before(node_id: str) -> set[str]:
        seen, todo = set(), [_split_ref(r)[0] for r in nodes[node_id]["after"]]
        while todo:
            current = todo.pop()
            if current not in seen:
                seen.add(current)
                todo.extend(_split_ref(r)[0] for r in nodes[current]["after"])
        return seen

    for node_id, node in nodes.items():
        allowed = before(node_id)
        for text in _strings(node):
            for match in _TEMPLATE.finditer(text):
                head = match.group(1).split(".")[0]
                if head in ("input", "secrets", "run", "event") or head in ("item", "index") and node["type"] == "loop":
                    continue
                if head not in nodes:
                    raise ValueError(_("node “{id}” uses {{{{{ref}}}}}: there's no node “{head}”.").format(
                        id=node_id, ref=match.group(1), head=head))
                if head not in allowed:
                    raise ValueError(_("node “{id}” uses {{{{{ref}}}}} but doesn't wait for “{head}” (add it to "
                                       "“after”).").format(id=node_id, ref=match.group(1), head=head))


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for k, v in value.items() if k not in ("id", "type", "after") for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def validate(definition) -> dict:
    """A clean copy of a workflow definition, or ValueError saying what's wrong (in words for the user)."""
    if not isinstance(definition, dict):
        raise ValueError(_("A workflow is a JSON object."))
    if "steps" in definition and "nodes" not in definition:
        raise ValueError(_("This is a Hooks template (it has “steps”): import it with `ccc hooks import`."))
    clean = {"name": valid_name(definition.get("name"))}
    for key in ("title", "description"):
        if key in definition:
            clean[key] = _str(definition, key, _("the workflow"))
    inputs = definition.get("inputs", {})
    if not isinstance(inputs, dict):
        raise ValueError(_("“inputs” maps input names to {\"default\": …, \"description\": …}."))
    clean["inputs"] = {}
    for name, spec in inputs.items():
        if not isinstance(name, str) or not _NODE_ID.match(name):
            raise ValueError(_("An input's name is letters, digits, _ - : {name}").format(name=name))
        spec = spec if isinstance(spec, dict) else {"default": spec}
        where = _("input “{name}”").format(name=name)
        clean["inputs"][name] = {"default": _str(spec, "default", where), "description": _str(spec, "description",
                                                                                                where)}
    triggers = definition.get("triggers", [{"type": "manual"}])
    if not isinstance(triggers, list):
        raise ValueError(_("“triggers” is a list."))
    clean["triggers"] = []
    for trigger in triggers:
        kind = trigger.get("type") if isinstance(trigger, dict) else None
        if kind not in TRIGGER_TYPES:
            raise ValueError(_("A trigger's “type” is one of {types}.").format(types=", ".join(TRIGGER_TYPES)))
        if kind == "schedule":
            cron = trigger.get("cron")
            if not isinstance(cron, str):
                raise ValueError(_("A schedule trigger needs “cron”, e.g. \"0 7 * * 1-5\"."))
            Cron.parse(cron)  # ValueError with what's wrong
            clean["triggers"].append({"type": "schedule", "cron": cron.strip()})
        elif kind in ("manual", "webhook"):
            clean["triggers"].append({"type": kind})
        else:
            from ccc import pipeline_events

            clean["triggers"].append(pipeline_events.validate_trigger(trigger, clean["name"]))
    clean["concurrency"] = _int(definition, "concurrency", _("the workflow"), 1, MAX_CONCURRENCY, 1)
    raw_nodes = definition.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise ValueError(_("A workflow needs a list of nodes."))
    if len(raw_nodes) > MAX_NODES:
        raise ValueError(_("A workflow has at most {n} nodes.").format(n=MAX_NODES))
    nodes = [_node(raw, i) for i, raw in enumerate(raw_nodes)]
    ids = [n["id"] for n in nodes]
    duplicate = next((i for i in ids if ids.count(i) > 1), None)
    if duplicate:
        raise ValueError(_("Two nodes are called “{id}”.").format(id=duplicate))
    _check_graph(nodes)
    clean["nodes"] = nodes
    _references(clean)
    return clean


def trigger_text(trigger: dict) -> str:
    if trigger["type"] == "manual":
        return _("manually")
    if trigger["type"] == "schedule":
        return _("schedule {cron}").format(cron=trigger["cron"])
    from ccc import pipeline_events

    return pipeline_events.describe(trigger)


def watches(definition: dict) -> bool:
    """Something starts it on its own: a schedule or an event (what Space switches on and off)."""
    return any(t["type"] != "manual" for t in definition["triggers"])


def title(definition: dict) -> str:
    return definition.get("title") or definition["name"]


def schedules(definition: dict) -> list[str]:
    return [t["cron"] for t in definition.get("triggers", []) if t["type"] == "schedule"]


def next_run(definition: dict, after: datetime) -> datetime | None:
    """When the earliest schedule of the workflow runs it next; None without one."""
    times = [t for t in (Cron.parse(c).next_after(after) for c in schedules(definition)) if t is not None]
    return min(times) if times else None


def describe(definition: dict) -> str:
    """One line: the nodes in their order, e.g. "issues (HTTP) → sum (AI) → tell (notify)"."""
    order = _check_graph(definition["nodes"])
    kinds = {n["id"]: n["type"] for n in definition["nodes"]}
    return " → ".join(f"{node_id} ({_(KIND_LABELS[kinds[node_id]])})" for node_id in order)


def details(definition: dict) -> str:
    """Everything a workflow would do — what an import shows before it saves anything: each node's prompt,
    command, URL and what it waits for. A workflow from someone else runs commands on your machine."""
    lines = [f"{title(definition)} ({definition['name']})"]
    if definition.get("description"):
        lines.append(definition["description"])
    triggers = [trigger_text(t) for t in definition["triggers"]]
    lines.append(_("Triggers: {triggers}").format(triggers=", ".join(triggers) or _("none")))
    for name, spec in definition["inputs"].items():
        lines.append(_("Input {name} (default “{default}”)").format(name=name, default=spec["default"]))
    for node in definition["nodes"]:
        head = f"• {node['id']} [{_(KIND_LABELS[node['type']])}]"
        if node["after"]:
            head += " " + _("after {nodes}").format(nodes=", ".join(node["after"]))
        lines.append(head)
        for key in ("agent", "model", "folder", "command", "method", "url", "value", "op", "arg", "text", "prompt",
                    "conversation", "workflow", "seconds", "until", "platform", "server", "repo", "action", "number",
                    "title", "labels", "head", "base", "token_secret", "path", "content", "items"):
            value = node.get(key)
            if value:
                lines.append(f"    {key}: {value}")
        if node["type"] == "loop":
            lines.append(f"    node: {json.dumps(node['node'], ensure_ascii=False)}")
        for key in ("headers", "env", "inputs", "values"):
            for k, v in node.get(key, {}).items():
                lines.append(f"    {key}.{k}: {v}")
        if "body" in node:
            lines.append(f"    body: {node['body'] if isinstance(node['body'], str) else json.dumps(node['body'])}")
    return "\n".join(lines)


def read_definition(path: str | Path) -> dict:
    path = Path(path).expanduser()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(_("Can't read {path}: {error}").format(path=path, error=exc.strerror or exc)) from None
    except ValueError as exc:
        raise ValueError(_("{path} isn't valid JSON: {error}").format(path=path, error=exc)) from None
    if isinstance(data, dict) and "name" not in data:
        data = {**data, "name": path.name.removesuffix(EXPORT_SUFFIX).removesuffix(".json")}
    return validate(data)


def save(storage, definition: dict, now: datetime | None = None) -> dict:
    clean = validate(definition)
    storage.save_pipeline(clean["name"], clean, next_run(clean, now or datetime.now()))
    return clean


def set_enabled(storage, name: str, enabled: bool, now: datetime | None = None) -> bool:
    pipeline = storage.find_pipeline(name)
    if pipeline is None:
        return False
    storage.update_pipeline(name, enabled=enabled,
                            next_run_at=next_run(pipeline.definition, now or datetime.now()) if enabled else None)
    return True


def export(storage, name: str, folder: str | Path) -> Path:
    pipeline = storage.find_pipeline(name)
    if pipeline is None:
        raise ValueError(_("No workflow “{name}”.").format(name=name))
    path = Path(folder).expanduser() / f"{name}{EXPORT_SUFFIX}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pipeline.definition, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


# --- runs ----------------------------------------------------------------------------------------


def start(storage, name: str, values: dict[str, str] | None = None, trigger: str = "manual",
          here: bool = False, event: dict | None = None) -> PipelineRun:
    """Queue a run for the daemon — or, here=True, one the caller runs itself (execute()), which the daemon then
    leaves alone. Inputs not given take their defaults."""
    pipeline = storage.find_pipeline(name)
    if pipeline is None:
        raise ValueError(_("No workflow “{name}”.").format(name=name))
    values = dict(values or {})
    unknown = sorted(set(values) - set(pipeline.definition["inputs"]))
    if unknown:
        raise ValueError(_("The workflow has no input {names}.").format(names=", ".join(unknown)))
    inputs = {k: values.get(k, spec["default"]) for k, spec in pipeline.definition["inputs"].items()}
    return storage.add_pipeline_run(name, pipeline.definition, trigger, inputs,
                                    PipelineStatus.RUNNING if here else PipelineStatus.QUEUED, event=event)


def downstream(definition: dict, node_id: str) -> set[str]:
    """The node and everything that (indirectly) waits for it."""
    found, todo = set(), [node_id]
    while todo:
        current = todo.pop()
        if current in found:
            continue
        found.add(current)
        todo.extend(n["id"] for n in definition["nodes"] if current in {_split_ref(r)[0] for r in n["after"]})
    return found


def final_states(storage, run_id: int) -> dict[str, tuple[str, dict | None]]:
    """node → (how its last attempt ended, its output when it can be read back)."""
    found: dict[str, tuple[str, dict | None]] = {}
    for node in storage.node_runs(run_id):
        output = None
        if node.status in ("done", "reused") and node.output:
            try:
                output = json.loads(node.output)
            except ValueError:
                output = None
        elif node.status == "error":
            output = {"error": node.error}
        found[node.node] = (node.status, output)
    return found


def rerun_from(storage, run_id: int, node_id: str) -> PipelineRun:
    """A new run of the same definition and inputs that takes over what the nodes before `node_id` gave back in
    run `run_id` and runs `node_id` and everything after it again."""
    old = storage.find_pipeline_run(run_id)
    if old is None:
        raise ValueError(_("No workflow run {id}.").format(id=run_id))
    if node_id not in {n["id"] for n in old.definition["nodes"]}:
        raise ValueError(_("The run has no node “{id}”.").format(id=node_id))
    again = downstream(old.definition, node_id)
    states = final_states(storage, run_id)
    outputs, skipped = {}, []
    for node in old.definition["nodes"]:
        if node["id"] in again:
            continue
        status, output = states.get(node["id"], ("", None))
        if status == "skipped":
            skipped.append(node["id"])
        elif output is not None and (status in ("done", "reused") or node["continue_on_error"]):
            outputs[node["id"]] = output
        else:
            raise ValueError(_("“{id}” didn't end in run {run} (or what it gave back was too long to keep): start "
                               "the whole workflow again.").format(id=node["id"], run=run_id))
    return storage.add_pipeline_run(old.pipeline, old.definition, old.trigger, old.input, event=old.event,
                                    resume={"from": node_id, "run": run_id, "outputs": outputs, "skipped": skipped})


def stop(storage, run_id: int) -> bool:
    """Ask a run to stop: a queued one stops at once, a running one when the daemon sees it (within a second)."""
    run = storage.find_pipeline_run(run_id)
    if run is None or run.status in FINISHED:
        return False
    if run.status == PipelineStatus.QUEUED:
        storage.update_pipeline_run(run_id, status=PipelineStatus.STOPPED, finished_at=datetime.now(),
                                    error=_("Stopped before it started."))
    else:
        storage.update_pipeline_run(run_id, status=PipelineStatus.STOPPING)
    return True


def answer(storage, run_id: int, approve: bool, note: str = "", node: str | None = None) -> str | None:
    """Approve or reject the approval node a run waits at; the node's id, or None when nothing waits."""
    waiting = [n for n in storage.node_runs(run_id) if n.status == "waiting" and (node is None or n.node == node)]
    if not waiting:
        return None
    storage.set_node_run_status(waiting[-1].id, "approved" if approve else "rejected", note)
    return waiting[-1].node


def waiting_node(storage, run_id: int) -> str | None:
    found = [n.node for n in storage.node_runs(run_id) if n.status == "waiting"]
    return found[-1] if found else None


def _secret_values(secrets: dict[str, str], storage=None) -> list[str]:
    from ccc.notify import known_secrets

    return [*secrets.values(), *(known_secrets(storage) if storage is not None else [])]


def _clip(text: str, limit: int = STORED_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[: limit // 2] + "\n… " + _("({n} characters cut)").format(n=len(text) - limit) + " …\n" + \
        text[-limit // 2:]


class _Context:
    """What {{…}} can refer to during one run."""

    def __init__(self, run: PipelineRun, secrets: dict[str, str]):
        self.values: dict = {"input": dict(run.input), "secrets": dict(secrets), "event": dict(run.event),
                             "run": {"id": run.id, "trigger": run.trigger, "workflow": run.pipeline}}

    def lookup(self, ref: str):
        parts = ref.split(".")
        value = self.values
        for i, part in enumerate(parts):
            if isinstance(value, dict) and part in value:
                value = value[part]
            elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
                value = value[int(part)]
            else:
                where = ".".join(parts[: i + 1])
                raise NodeError(_("{{{{{ref}}}}}: there's no “{where}”.").format(ref=ref, where=where))
        return value

    def render(self, text: str) -> str:
        def one(match: re.Match) -> str:
            value = self.lookup(match.group(1))
            as_text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            if match.group(2) == "quote":
                return shlex.quote(as_text)
            if match.group(2) == "json":
                return json.dumps(value, ensure_ascii=False)
            return as_text

        return _TEMPLATE.sub(one, text)

    def child(self, **values) -> "_Context":
        """The same values plus some more (a loop's item and index)."""
        copy = _Context.__new__(_Context)
        copy.values = {**self.values, **values}
        return copy

    def render_value(self, text: str):
        """Like render(), but a text that is just one {{ref}} gives the value itself — a list stays a list."""
        whole = _TEMPLATE.fullmatch(text.strip())
        if whole and not whole.group(2):
            return self.lookup(whole.group(1))
        return self.render(text)

    def render_any(self, value):
        if isinstance(value, str):
            return self.render(value)
        if isinstance(value, dict):
            return {k: self.render_any(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.render_any(v) for v in value]
        return value


async def _process(argv: list[str], cwd: str, env: dict | None, stdin: bytes | None,
                   timeout: float) -> tuple[int, str, str]:
    """Run a program; on a timeout or when the run is stopped (cancelled) it is killed, never left running."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
    except OSError as exc:
        raise NodeError(_("Can't start {program}: {error}").format(program=argv[0], error=exc.strerror or exc)) \
            from None
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except BaseException as exc:  # the timeout, or the run being stopped
        try:
            os.killpg(proc.pid, 9)
        except (ProcessLookupError, PermissionError):
            pass
        await proc.wait()
        if isinstance(exc, asyncio.TimeoutError):
            raise NodeError(_("Timed out after {n} s.").format(n=int(timeout))) from None
        raise
    return proc.returncode or 0, out.decode("utf-8", errors="replace"), err.decode("utf-8", errors="replace")


def _folder(raw: str) -> str:
    folder = Path(raw).expanduser() if raw else Path.home()
    if not folder.is_dir():
        raise NodeError(_("The folder {folder} doesn't exist.").format(folder=folder))
    return str(folder)


def _parse_json(text: str):
    """Claude's answer as JSON — also when it's wrapped in a ``` fence."""
    stripped = text.strip()
    fence = re.match(r"^```[A-Za-z]*\n(.*)\n```$", stripped, re.S)
    if fence:
        stripped = fence.group(1)
    return json.loads(stripped)


async def run_ai(node: dict, ctx: _Context) -> dict:
    from ccc import backends, profiles, runner

    prompt = ctx.render(node["prompt"])
    if node["json"]:
        prompt += "\n\n" + "Answer with JSON only: no other text, no code fence."
    folder = _folder(ctx.render(node["folder"]))
    agent_name = ctx.render(node["agent"])
    agent = profiles.get(agent_name) if agent_name else None
    if agent_name and agent is None:
        raise NodeError(_("There's no agent profile “{name}” (ccc profile list).").format(name=agent_name))
    session = str(uuid.uuid4())
    from ccc import ccc_events

    env = ccc_events.chain_env(profiles.env_for(agent_name))  # what the agent runs knows its workflow (loops)
    if agent is not None and agent.is_command:
        argv = backends.run_command(agent, session, prompt, False, folder)
        refused = backends.too_long(argv)
        if refused:
            raise NodeError(refused)
        code, out, err = await _process(argv, folder, env, None, node["timeout"])
        result = backends.classify(out, err, code, session)
    else:
        flags = ["--permission-mode", "bypassPermissions", "--no-session-persistence",
                 *(["--model", node["model"]] if node["model"] else [])]
        argv = runner.build_command(session, prompt, False, flags, None, folder, agent_name)
        stdin = prompt.encode("utf-8", errors="replace") if runner.prompt_on_stdin(prompt) else None
        code, out, err = await _process(argv, folder, env, stdin, node["timeout"])
        result = runner.classify_output(out, err, code)
    if result.status != RunStatus.SUCCESS:
        raise NodeError(result.error_text or _("The agent ended with {status}.").format(status=result.status.value))
    text = result.result_text or ""
    output = {"text": text, "json": None}
    if node["json"]:
        try:
            output["json"] = _parse_json(text)
        except ValueError:
            raise NodeError(_("The answer isn't JSON: {start}").format(start=text[:200])) from None
    return output


async def run_shell(node: dict, ctx: _Context) -> dict:
    command = ctx.render(node["command"])
    from ccc import ccc_events

    env = {**ccc_events.chain_env(), **{k: ctx.render(v) for k, v in node["env"].items()}}
    code, out, err = await _process(["/bin/sh", "-c", command], _folder(ctx.render(node["folder"])), env, None,
                                    node["timeout"])
    if code != 0 and not node["allow_failure"]:
        raise NodeError(_("Exit code {code}: {stderr}").format(code=code, stderr=(err or out).strip()[-2000:]))
    return {"stdout": out, "stderr": err, "exit_code": code}


def _http_request(method: str, url: str, headers: dict[str, str], data: bytes | None, timeout: float):
    if not url.startswith(("http://", "https://")):
        raise NodeError(_("Only http:// and https:// addresses: {url}").format(url=url))
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 - the scheme is checked above
    except urllib.error.HTTPError as exc:
        response = exc
    except (urllib.error.URLError, OSError) as exc:
        raise NodeError(_("The request failed: {error}").format(error=getattr(exc, "reason", exc))) from None
    with response:
        body = response.read(HTTP_MAX_BYTES + 1)
        status = response.status if hasattr(response, "status") else response.code
        return status, dict(response.headers.items()), body


async def run_http(node: dict, ctx: _Context) -> dict:
    url = ctx.render(node["url"])
    headers = {k: ctx.render(v) for k, v in node["headers"].items()}
    data = None
    if "body" in node:
        body = ctx.render_any(node["body"])
        if isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
    headers.setdefault("User-Agent", "ccc-workflow")
    status, response_headers, raw = await asyncio.wait_for(
        asyncio.to_thread(_http_request, node["method"], url, headers, data, node["timeout"]), node["timeout"] + 5)
    if len(raw) > HTTP_MAX_BYTES:
        raise NodeError(_("The response is bigger than {n} MB.").format(n=HTTP_MAX_BYTES // (1024 * 1024)))
    text = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text) if text.strip() else None
    except ValueError:
        parsed = None
    if status >= 400 and not node["allow_failure"]:
        raise NodeError(_("HTTP {status}: {body}").format(status=status, body=text.strip()[:2000]))
    return {"status": status, "headers": response_headers, "body": text, "json": parsed}


def run_file(node: dict, ctx: _Context) -> dict:
    path = Path(ctx.render(node["path"])).expanduser()
    action = node["action"]
    try:
        if action == "read":
            if path.stat().st_size > FILE_MAX_BYTES:
                raise NodeError(_("{path} is bigger than {n} MB.").format(path=path, n=FILE_MAX_BYTES // (1024 * 1024)))
            content = path.read_text(encoding="utf-8", errors="replace")
            return {"content": content, "size": len(content.encode("utf-8")), "path": str(path)}
        if action == "list":
            if not path.is_dir():
                raise NodeError(_("{path} isn't a folder.").format(path=path))
            return {"files": sorted(p.name for p in path.iterdir()), "path": str(path)}
        content = ctx.render(node["content"])
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a" if action == "append" else "w", encoding="utf-8") as f:
            f.write(content)
        return {"path": str(path), "bytes": len(content.encode("utf-8"))}
    except OSError as exc:
        raise NodeError(_("{path}: {error}").format(path=path, error=exc.strerror or exc)) from None


async def run_forge(node: dict, ctx: _Context) -> dict:
    """An action on GitHub or a Forgejo / Gitea server, through its REST API (the two are alike enough)."""
    repo = ctx.render(node["repo"])
    number = ctx.render(node["number"]).strip()
    token = ctx.values["secrets"].get(node["token_secret"], "") if node["token_secret"] else ""
    if node["platform"] == "github":
        base = f"https://api.github.com/repos/{repo}"
        headers = {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})}
    else:
        base = f"{node['server']}/api/v1/repos/{repo}"
        headers = {"Accept": "application/json", **({"Authorization": f"token {token}"} if token else {})}
    action = node["action"]
    if action in ("comment", "close_issue", "add_labels") and not number.isdigit():
        raise NodeError(_("“number” isn't an issue / PR number: {number}").format(number=number))
    body = ctx.render(node["body"])
    labels = [lab.strip() for lab in ctx.render(node["labels"]).split(",") if lab.strip()]
    if action == "comment":
        method, url, payload = "POST", f"{base}/issues/{number}/comments", {"body": body}
    elif action == "create_issue":
        method, url, payload = "POST", f"{base}/issues", {"title": ctx.render(node["title"]), "body": body}
        if labels and node["platform"] == "github":
            payload["labels"] = labels
    elif action == "close_issue":
        method, url, payload = "PATCH", f"{base}/issues/{number}", {"state": "closed"}
    elif action == "add_labels":
        method, url, payload = "POST", f"{base}/issues/{number}/labels", {"labels": labels}
    else:
        method, url, payload = "POST", f"{base}/pulls", {"title": ctx.render(node["title"]), "body": body,
                                                         "head": ctx.render(node["head"]), "base": ctx.render(node["base"])}
    headers.update({"Content-Type": "application/json", "User-Agent": "ccc-workflow"})
    status, _headers, raw = await asyncio.to_thread(_http_request, method, url, headers,
                                                    json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                                    node["timeout"])
    text = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text) if text.strip() else None
    except ValueError:
        parsed = None
    if status >= 400:
        raise NodeError(_("HTTP {status}: {body}").format(status=status, body=text.strip()[:2000]))
    link = parsed.get("html_url", "") if isinstance(parsed, dict) else ""
    return {"status": status, "json": parsed, "url": link}


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        raise NodeError(_("“{value}” isn't a number.").format(value=value)) from None


def decide(op: str, value: str, arg: str) -> bool:
    if op == "equals":
        return value == arg
    if op == "not_equals":
        return value != arg
    if op == "contains":
        return arg in value
    if op == "not_contains":
        return arg not in value
    if op == "matches":
        return re.search(arg, value) is not None
    if op in ("gt", "lt", "gte", "lte"):
        a, b = _number(value), _number(arg)
        return {"gt": a > b, "lt": a < b, "gte": a >= b, "lte": a <= b}[op]
    if op == "empty":
        return not value.strip()
    if op == "not_empty":
        return bool(value.strip())
    return value.strip().lower() not in ("", "0", "false", "no", "null", "none")


async def run_if(node: dict, ctx: _Context) -> dict:
    value = ctx.render(node["value"])
    return {"result": decide(node["op"], value, ctx.render(node["arg"])), "value": value}


def _seconds_until(clock: str, now: datetime) -> float:
    hour, minute = (int(x) for x in clock.split(":"))
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


async def run_wait(node: dict, ctx: _Context) -> dict:
    seconds = node["seconds"] or _seconds_until(node["until"], datetime.now())
    if seconds > node["timeout"]:
        raise NodeError(_("It would wait {n} s, longer than its timeout.").format(n=int(seconds)))
    await asyncio.sleep(seconds)
    return {"waited": int(seconds)}


class Executors:
    """What runs each kind of node; tests put their own in."""

    def __init__(self, notifier=None, storage=None, poll: float = 1.0,
                 **overrides: Callable[[dict, _Context], Awaitable[dict]]):
        self.notifier = notifier
        self.storage = storage
        self.poll = poll
        self.by_kind = {"ai": run_ai, "shell": run_shell, "http": run_http, "if": run_if, "wait": run_wait,
                        **overrides}

    async def run(self, node: dict, ctx: _Context, outputs: dict, active: list[str], record: int | None = None) -> dict:
        kind = node["type"]
        if kind == "merge":
            return {"inputs": {node_id: outputs[node_id] for node_id in active}}
        if kind == "notify":
            text = ctx.render(node["text"])
            sent = bool(self.notifier and await asyncio.to_thread(self.notifier.send_now, text, CAT_RESULTS))
            return {"sent": sent}
        if kind in self.by_kind:
            return await asyncio.wait_for(self.by_kind[kind](node, ctx), node["timeout"] + 30)
        if kind == "approval":
            return await asyncio.wait_for(self._approval(node, ctx, record), node["timeout"])
        if kind == "set":
            return {name: ctx.render_value(template) for name, template in node["values"].items()}
        if kind == "file":
            return await asyncio.wait_for(asyncio.to_thread(run_file, node, ctx), node["timeout"])
        if kind == "forge":
            return await asyncio.wait_for(run_forge(node, ctx), node["timeout"] + 5)
        if kind == "loop":
            return await asyncio.wait_for(self._loop(node, ctx, outputs, record), node["timeout"])
        if kind == "conversation":
            return await asyncio.wait_for(self._conversation(node, ctx), node["timeout"])
        return await asyncio.wait_for(self._workflow(node, ctx), node["timeout"])

    async def _loop(self, node: dict, ctx: _Context, outputs: dict, record: int | None) -> dict:
        items = ctx.render_value(node["items"])
        if isinstance(items, str):
            try:
                items = json.loads(items)
            except ValueError:
                items = [line for line in items.splitlines() if line.strip()]
        if isinstance(items, dict):
            items = [{"key": k, "value": v} for k, v in items.items()]
        if not isinstance(items, list):
            raise NodeError(_("“items” isn't a list."))
        if len(items) > LOOP_MAX_ITEMS:
            raise NodeError(_("A loop takes at most {n} items.").format(n=LOOP_MAX_ITEMS))
        inner = {**node["node"], "id": node["id"], "after": []}
        gate = asyncio.Semaphore(node["concurrency"])

        async def one(index: int, item) -> dict:
            async with gate:
                each = ctx.child(item=item, index=index)
                try:
                    return await self.run(inner, each, outputs, [], record)
                except NodeError as exc:
                    if inner["continue_on_error"]:
                        return {"error": str(exc)}
                    raise NodeError(_("Item {n}: {error}").format(n=index, error=exc)) from None

        results = await asyncio.gather(*(one(i, item) for i, item in enumerate(items)))
        return {"results": list(results), "count": len(results)}

    async def _approval(self, node: dict, ctx: _Context, record: int | None) -> dict:
        text = ctx.render(node["text"])
        run_id = ctx.values["run"]["id"]
        self.storage.set_node_run_status(record, "waiting")
        if self.notifier is not None:
            from ccc.notify import CAT_ATTENTION

            self.notifier.notify(_("⏸ Workflow “{name}” (run {id}) waits for your approval: {text}\n"
                                   "ccc workflow approve {id} · reject {id} — or in the Workflow tab (W).").format(
                name=ctx.values["run"]["workflow"], id=run_id, text=text), CAT_ATTENTION)
        while True:
            await asyncio.sleep(self.poll)
            current = self.storage.find_node_run(record)
            if current is None or current.status == "waiting":
                continue
            if current.status == "approved":
                return {"approved": True, "note": current.output}
            raise NodeError(_("Rejected{note}").format(note=f": {current.output}" if current.output else "."))

    async def _conversation(self, node: dict, ctx: _Context) -> dict:
        from ccc.models import ItemStatus
        from ccc.routines_cli import conversation_id

        try:
            queue_id = conversation_id(self.storage, ctx.render(node["conversation"]))
        except ValueError as exc:
            raise NodeError(str(exc)) from None
        item = self.storage.add_queue_item(queue_id, ctx.render(node["prompt"]))
        while True:
            await asyncio.sleep(max(self.poll, 2.0) if self.poll >= 1 else self.poll)
            current = self.storage.get_item(item.id)
            if current is None:
                raise NodeError(_("The task was removed from the conversation."))
            if current.status in (ItemStatus.PENDING, ItemStatus.RUNNING):
                continue
            runs = self.storage.runs_of_item(item.id)
            last = runs[-1] if runs else None
            text = (last.result_text or last.error_text or "") if last else ""
            queue = self.storage.find_queue(queue_id)
            if current.status != ItemStatus.DONE:
                raise NodeError(_("The task ended as {status}: {text}").format(status=current.status.value,
                                                                              text=text[:2000]))
            return {"status": current.status.value, "text": text, "conversation": queue.name if queue else ""}

    async def _workflow(self, node: dict, ctx: _Context) -> dict:
        depth = int(ctx.values["event"].get("depth", 0)) + 1
        if depth > MAX_DEPTH:
            raise NodeError(_("Workflows run each other deeper than {n}.").format(n=MAX_DEPTH))
        values = {k: ctx.render(v) for k, v in node["inputs"].items()}
        chain = [*(ctx.values["event"].get("chain") or []), ctx.values["run"]["workflow"]]
        try:
            child = start(self.storage, node["workflow"], values, trigger="workflow", here=True,
                          event={"parent_run": ctx.values["run"]["id"], "depth": depth, "chain": chain})
        except ValueError as exc:
            raise NodeError(str(exc)) from None
        finished = await execute(self.storage, child, Executors(self.notifier, self.storage, self.poll,
                                                                **{k: v for k, v in self.by_kind.items()}))
        outputs = {n: out for n, (status, out) in final_states(self.storage, child.id).items() if out is not None}
        if finished.status != PipelineStatus.SUCCEEDED:
            raise NodeError(_("Run {id} of “{name}” {status}: {error}").format(
                id=child.id, name=node["workflow"], status=_(STATUS_LABELS[finished.status]), error=finished.error))
        return {"run": child.id, "status": finished.status.value, "outputs": outputs}


def _shown_input(node: dict, ctx: _Context) -> str:
    """What the history shows a node was given: its prompt / command / URL with the values filled in."""
    key = {"ai": "prompt", "shell": "command", "http": "url", "if": "value", "notify": "text", "approval": "text",
           "conversation": "prompt", "workflow": "workflow", "wait": "until", "forge": "action", "file": "path",
           "loop": "items"}.get(node["type"])
    if key is None:
        return ""
    try:
        return ctx.render(node[key])
    except NodeError as exc:
        return str(exc)


async def execute(storage, run: PipelineRun, executors: Executors | None = None,
                  secrets: dict[str, str] | None = None, poll: float = 1.0) -> PipelineRun:
    """Run every node of a run (in parallel where the graph lets them) and record what each did. What ccc does
    meanwhile on the run's behalf raises events that know they come from it (ccc_events: no loops)."""
    from ccc import ccc_events

    chain = [n for n in (run.event.get("chain") or []) if isinstance(n, str)]
    token = ccc_events.set_chain([*chain, run.pipeline])
    try:
        return await _execute(storage, run, executors, secrets, poll)
    finally:
        ccc_events.reset_chain(token)


async def _execute(storage, run: PipelineRun, executors: Executors | None, secrets: dict[str, str] | None,
                   poll: float) -> PipelineRun:
    executors = executors or Executors()
    if executors.storage is None:
        executors.storage = storage
    secrets = pipeline_secrets.load() if secrets is None else secrets
    masked = _secret_values(secrets, storage)

    def clean(text: str) -> str:
        return _clip(redact(text, masked))

    definition = run.definition
    nodes = {n["id"]: n for n in definition["nodes"]}
    ctx = _Context(run, secrets)
    outputs: dict[str, dict] = ctx.values  # node outputs live next to input / secrets / run
    state: dict[str, str] = {node_id: "pending" for node_id in nodes}  # pending | running | done | skipped | error
    storage.update_pipeline_run(run.id, status=PipelineStatus.RUNNING, started_at=datetime.now())
    tasks: dict[asyncio.Task, str] = {}
    failure = ""
    for node_id, output in run.resume.get("outputs", {}).items():
        if node_id in nodes:
            outputs[node_id] = output
            state[node_id] = "error" if set(output) == {"error"} else "done"
            storage.add_node_run(run.id, node_id, nodes[node_id]["type"], 1, status="reused",
                                 output=clean(json.dumps(output, ensure_ascii=False, indent=1)))
    for node_id in run.resume.get("skipped", []):
        if node_id in nodes:
            state[node_id] = "skipped"
            storage.add_node_run(run.id, node_id, nodes[node_id]["type"], 1, status="skipped")

    def taken(ref: str) -> bool | None:
        """Did the run go along this edge? None while it can't be told yet."""
        base, branch = _split_ref(ref)
        if state[base] in ("pending", "running"):
            return None
        if state[base] not in ("done", "error"):  # skipped
            return False
        if branch is None:
            return True
        return bool(outputs.get(base, {}).get("result")) == (branch == "true")

    async def attempt(node: dict, active: list[str]) -> dict:
        tries = node["retries"] + 1
        for n in range(1, tries + 1):
            record = storage.add_node_run(run.id, node["id"], node["type"], n, input=clean(_shown_input(node, ctx)))
            try:
                output = await executors.run(node, ctx, outputs, active, record)
            except asyncio.CancelledError:
                storage.finish_node_run(record, "error", error=_("Stopped."))
                raise
            except Exception as exc:  # noqa: BLE001 - whatever a node does wrong ends up in its history
                if isinstance(exc, asyncio.TimeoutError):
                    message = _("Timed out after {n} s.").format(n=node["timeout"])
                else:
                    message = str(exc) if isinstance(exc, NodeError) else f"{type(exc).__name__}: {exc}"
                storage.finish_node_run(record, "error", error=clean(message))
                if n == tries:
                    raise NodeError(message) from None
                await asyncio.sleep(node["retry_delay"])
                continue
            storage.finish_node_run(record, "done", output=clean(json.dumps(output, ensure_ascii=False, indent=1)))
            return output
        raise AssertionError("unreachable")

    try:
        while True:
            progressed = False
            for node_id, node in nodes.items():
                if state[node_id] != "pending":
                    continue
                edges = [taken(ref) for ref in node["after"]]
                if any(e is None for e in edges):
                    continue
                active = [_split_ref(ref)[0] for ref, e in zip(node["after"], edges) if e]
                go = any(edges) if node["type"] == "merge" else all(edges)
                progressed = True
                if not go:
                    state[node_id] = "skipped"
                    storage.add_node_run(run.id, node_id, node["type"], 1, status="skipped")
                    continue
                state[node_id] = "running"
                tasks[asyncio.create_task(attempt(node, active))] = node_id
            if not tasks:
                if progressed and any(s == "pending" for s in state.values()):
                    continue  # a skip above unblocked more nodes: look again
                break
            done, _pending = await asyncio.wait(tasks, timeout=poll, return_when=asyncio.FIRST_COMPLETED)
            current = storage.find_pipeline_run(run.id)
            if current is not None and current.status == PipelineStatus.STOPPING:
                failure = "stopped"
                break
            for task in done:
                node_id = tasks.pop(task)
                try:
                    outputs[node_id] = task.result()
                    state[node_id] = "done"
                except NodeError as exc:
                    if nodes[node_id]["continue_on_error"]:
                        outputs[node_id] = {"error": str(exc)}
                        state[node_id] = "error"
                    else:
                        state[node_id] = "error"
                        failure = _("Node “{id}” failed: {error}").format(id=node_id, error=str(exc))
            if failure:
                break
    finally:
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    if failure == "stopped":
        status, error = PipelineStatus.STOPPED, _("Stopped.")
    elif failure:
        status, error = PipelineStatus.FAILED, clean(failure)
    else:
        status, error = PipelineStatus.SUCCEEDED, ""
    storage.update_pipeline_run(run.id, status=status, error=error, finished_at=datetime.now())
    finished = storage.find_pipeline_run(run.id)
    if status == PipelineStatus.FAILED and executors.notifier is not None:
        executors.notifier.notify(_("✖ Workflow “{name}” (run {id}) failed: {error}").format(
            name=title(definition), id=run.id, error=error), CAT_RESULTS)
    return finished


# --- the daemon ----------------------------------------------------------------------------------

_running: dict[int, asyncio.Task] = {}


def recover_interrupted(storage) -> int:
    """Runs the daemon was running when it stopped can't go on: they end as failed."""
    count = 0
    for run in storage.list_pipeline_runs(statuses=(PipelineStatus.RUNNING, PipelineStatus.STOPPING)):
        storage.update_pipeline_run(run.id, status=PipelineStatus.FAILED, finished_at=datetime.now(),
                                    error=_("Interrupted: ccc's daemon stopped while it ran."))
        count += 1
    return count


def fire_schedules(storage, now: datetime | None = None) -> list[PipelineRun]:
    """Queue a run of every workflow whose schedule is due — once, however many times it was missed — unless
    one of it waits to start already."""
    now = now or datetime.now()
    fired = []
    for pipeline in storage.list_pipelines():
        if not pipeline.enabled or pipeline.next_run_at is None or pipeline.next_run_at > now:
            continue
        storage.update_pipeline(pipeline.name, next_run_at=next_run(pipeline.definition, now))
        if storage.list_pipeline_runs(pipeline.name, statuses=(PipelineStatus.QUEUED,), limit=1):
            continue
        fired.append(start(storage, pipeline.name, trigger="schedule"))
    return fired


async def tick(storage, notifier=None, executors_factory: Callable[[], Executors] | None = None,
               now: datetime | None = None) -> list[PipelineRun]:
    """Fire due schedules and start the queued runs each workflow has room for (its concurrency)."""
    for run_id in [r for r, task in _running.items() if task.done()]:
        task = _running.pop(run_id)
        if not task.cancelled() and task.exception() is not None:
            logger.error("workflow run %d crashed", run_id, exc_info=task.exception())
            storage.update_pipeline_run(run_id, status=PipelineStatus.FAILED, finished_at=datetime.now(),
                                        error=_("ccc failed while running it: {error}").format(
                                            error=type(task.exception()).__name__))
    fire_schedules(storage, now)
    from ccc import pipeline_events

    await pipeline_events.fire(storage, now)
    started = []
    queued = sorted(storage.list_pipeline_runs(statuses=(PipelineStatus.QUEUED,)), key=lambda r: r.id)
    running: dict[str, int] = {}
    for run in storage.list_pipeline_runs(statuses=(PipelineStatus.RUNNING, PipelineStatus.STOPPING)):
        running[run.pipeline] = running.get(run.pipeline, 0) + 1
    for run in queued:
        if run.id in _running:
            continue
        if running.get(run.pipeline, 0) >= run.definition.get("concurrency", 1):
            continue
        running[run.pipeline] = running.get(run.pipeline, 0) + 1
        executors = executors_factory() if executors_factory else Executors(notifier)
        storage.update_pipeline_run(run.id, status=PipelineStatus.RUNNING, started_at=datetime.now())
        _running[run.id] = asyncio.create_task(execute(storage, run, executors))
        started.append(run)
    return started
