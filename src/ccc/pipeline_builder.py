"""The AI builder of workflows (#395, #222): say in words what a workflow
should do — or what to change in one — and Claude writes it. What comes
back is checked like any workflow (ccc.pipelines.validate); when it's
wrong, Claude gets the error and one more try. Nothing is saved here: the
caller shows the result (and, for a change, how it differs) first.

When a run fails, explain() asks Claude why — with the node, what it was
given and the error — and for a fixed workflow when the fix is in the
workflow itself.

Claude only reads here: a fresh `claude -p` with the reviewer's read-only
tools (ccc.reviews.TOOLS), so describing a workflow never runs anything."""
from __future__ import annotations

import difflib
import json
from collections.abc import Awaitable, Callable
from pathlib import Path

from ccc import ccc_events, pipeline_secrets, pipelines
from ccc.i18n import _
from ccc.models import RunStatus

TIMEOUT_SECONDS = 10 * 60
ATTEMPTS = 2

# What Claude needs to know to write a workflow: the format, as the user guide says it.
FORMAT = """\
A ccc workflow is one JSON object:
{
  "name": "letters-digits._-",            (required; at most 64 characters)
  "title": "Human title", "description": "what it does",
  "inputs": {"name": {"default": "text", "description": "…"}},   (values for a run: {{input.name}})
  "triggers": [{"type": "manual"}, {"type": "schedule", "cron": "m h dom mon dow"}],
  "concurrency": 1,                       (1–10 runs at once)
  "nodes": [ … ]                          (1–100)
}
A node: {"id": "letters_digits-", "type": …, "after": ["other_id", "check.true"], …}
- "after" lists the nodes it waits for; nodes without it start at once; nodes whose waits are met run in
  parallel. After an "if" node, "check.true" / "check.false" puts a node on one branch; the other branch is
  skipped together with everything waiting only for it, except a "merge".
- Every node may have "timeout" (seconds), "retries" (0–5), "retry_delay" (seconds) and
  "continue_on_error" (true: its error becomes its output {"error": "…"} and the run goes on).
Types and what they give back:
- "ai": {"prompt", "agent" (a command-profile name; "" = Claude Code), "model" ("opus", "sonnet", "haiku" or ""),
  "folder" (where it works; "" = home), "json" (true: the answer must be JSON, read into .json)} →
  {"text", "json"}. It runs with full permissions: it may change files and run commands in its folder.
- "shell": {"command" (/bin/sh), "folder", "env": {"NAME": "value"}, "allow_failure"} → {"stdout", "stderr",
  "exit_code"}. A non-zero exit fails it unless allow_failure.
- "http": {"method" (GET POST PUT PATCH DELETE HEAD), "url", "headers": {"Name": "value"}, "body" (text, or a
  JSON object/array sent as JSON), "allow_failure"} → {"status", "headers", "body", "json"}. Status ≥ 400
  fails it unless allow_failure.
- "if": {"value", "op" (equals not_equals contains not_contains matches gt lt gte lte empty not_empty true),
  "arg"} → {"result", "value"}.
- "merge": {} → {"inputs": {node: output}} of the nodes it waits for that ran.
- "notify": {"text"} → {"sent"}: a message to the user's Telegram / Discord.
- "approval": {"text"} → {"approved", "note"}: waits until the user approves (a rejection fails the node).
- "conversation": {"conversation" (a ccc conversation's name), "prompt"} → {"status", "text", "conversation"}:
  a task into that conversation's queue, and its answer.
- "workflow": {"workflow" (another workflow's name), "inputs": {"name": "value"}} → {"run", "status", "outputs"}.
- "wait": {"seconds"} or {"until": "HH:MM"} → {"waited"}.
- "forge": {"platform" (github or forgejo), "server" (forgejo only), "repo" ("owner/name"), "action" (comment
  create_issue close_issue add_labels create_pr), "number", "title", "body", "labels" ("a, b"), "head", "base",
  "token_secret" (a secret's name)} → {"status", "json", "url"}.
- "file": {"action" (read write append list), "path", "content"} → read: {"content", "size", "path"};
  write / append: {"path", "bytes"}; list: {"files", "path"}.
- "loop": {"items" (e.g. "{{issues.json}}": a list), "node": {a node without id / after, using {{item}} and
  {{index}}}, "concurrency"} → {"results": [each item's output], "count"}.
- "set": {"values": {"name": "{{node.field}} or text"}} → those names; "{{x}}" alone keeps lists and objects.
Event triggers (the workflow must be on): {"type": "webhook"}, {"type": "github", "repo": "owner/name", "what":
"issues" or "pulls", "token_secret"}, {"type": "forgejo", "server", "repo", "what"}, {"type": "poll", "url",
"items", "key", "every"}, {"type": "file", "path"}, {"type": "conversation", "conversation", "on": "done"},
{"type": "workflow", "workflow", "on": "succeeded"}, {"type": "ccc", "on": "<event>" or a list, "conversation",
"folder", "board"} — something ccc did: {ccc_events}; what started a run is {{event.…}}.
Values: {{node.field}} (deeper: {{node.json.items.0.title}}) — only of nodes the node (indirectly) waits for —,
{{input.name}}, {{secrets.NAME}}, {{run.id}}. "| quote" quotes a value for the shell ({{x.stdout | quote}}):
use it for every value put into a shell command. "| json" writes a value as JSON. Never put a key or token
into the workflow itself: use {{secrets.NAME}}.
"""
FORMAT = FORMAT.replace("{ccc_events}", "; ".join(f"{name} ({{{{event.…}}}}: {fields})"
                                                   for name, fields in ccc_events.EVENTS.items()))


def _available() -> str:
    from ccc import profiles

    agents = [p.name for p in profiles.list_profiles() if p.is_command]
    secrets = pipeline_secrets.names()
    lines = [f"Secrets the user has saved (use as {{{{secrets.NAME}}}}): {', '.join(secrets) or 'none'}."]
    lines.append(f"Agents of command profiles (for an ai node's \"agent\"): {', '.join(agents) or 'none'}.")
    return "\n".join(lines)


def build_prompt(description: str, existing: dict | None = None, error: str = "", answer: str = "") -> str:
    parts = [FORMAT, _available(), ""]
    if existing is None:
        parts.append("Write a ccc workflow that does this:")
    else:
        parts += ["This is a ccc workflow now:", json.dumps(existing, ensure_ascii=False, indent=2), "",
                  "Change it like this (keep its name and everything the change doesn't touch):"]
    parts.append(description.strip())
    if error:
        parts += ["", "Your last answer was:", answer[:20000], "", f"It is not a valid workflow: {error}",
                  "Correct it."]
    parts += ["", "Answer with the workflow's JSON only: no other text, no code fence."]
    return "\n".join(parts)


def explain_prompt(run, node_id: str, node_runs) -> str:
    node = next(n for n in run.definition["nodes"] if n["id"] == node_id)
    tries = [r for r in node_runs if r.node == node_id]
    last = tries[-1] if tries else None
    before = {r.node: r.output for r in node_runs if r.status in ("done", "reused") and r.node != node_id}
    return "\n".join([
        FORMAT, _available(), "",
        "A run of this ccc workflow failed:", json.dumps(run.definition, ensure_ascii=False, indent=2), "",
        f"The node that failed: {node_id}", json.dumps(node, ensure_ascii=False, indent=2),
        f"It was given: {last.input if last else ''}",
        f"Its error: {(last.error if last else '') or run.error}",
        f"The run's inputs: {json.dumps(run.input, ensure_ascii=False)}",
        "What the nodes before it gave back:", json.dumps(before, ensure_ascii=False)[:20000], "",
        "Explain in two to five sentences why it failed and what to do, in the language of the workflow's titles "
        "and descriptions (English when there are none). If changing the workflow fixes it, also give the whole "
        "fixed workflow.",
        'Answer with JSON only, no code fence: {"explanation": "…", "workflow": {…the fixed workflow…} or null}',
    ])


RunFn = Callable[[str, str], Awaitable[tuple[bool, str]]]


async def ask_claude(prompt: str, model: str = "") -> tuple[bool, str]:
    """(ok, Claude's answer or what went wrong) — a fresh `claude -p` that can only read, so nothing is run."""
    from ccc import reviews, runner

    argv = ["claude", "-p", "--output-format", "json", "--no-session-persistence", "--tools", reviews.TOOLS,
            "--permission-mode", "dontAsk", "--setting-sources", "user", *(["--model", model] if model else [])]
    stdin = prompt.encode("utf-8", errors="replace")
    try:
        code, out, err = await pipelines._process(argv, str(Path.home()), None, stdin, TIMEOUT_SECONDS)
    except pipelines.NodeError as exc:
        return False, str(exc)
    result = runner.classify_output(out, err, code)
    if result.status != RunStatus.SUCCESS:
        return False, result.error_text or _("Claude ended with {status}.").format(status=result.status.value)
    return True, result.result_text or ""


async def propose(description: str, existing: dict | None = None, model: str = "",
                  run_fn: RunFn | None = None) -> dict:
    """A valid workflow for the description (or the change), or ValueError with why there's none."""
    if not description.strip():
        raise ValueError(_("Say what the workflow should do."))
    run_fn = run_fn or ask_claude
    error, answer = "", ""
    for _attempt in range(ATTEMPTS):
        ok, answer = await run_fn(build_prompt(description, existing, error, answer), model)
        if not ok:
            raise ValueError(_("Claude couldn't answer: {error}").format(error=answer))
        try:
            proposed = pipelines._parse_json(answer)
            if existing is not None and isinstance(proposed, dict):
                proposed.setdefault("name", existing["name"])
            return pipelines.validate(proposed)
        except ValueError as exc:
            error = str(exc)
    raise ValueError(_("Claude's workflow isn't valid: {error}").format(error=error))


async def explain(storage, run_id: int, node_id: str | None = None, model: str = "",
                  run_fn: RunFn | None = None) -> tuple[str, dict | None]:
    """(why the run failed, a fixed workflow or None)."""
    run = storage.find_pipeline_run(run_id)
    if run is None:
        raise ValueError(_("No workflow run {id}.").format(id=run_id))
    node_runs = storage.node_runs(run_id)
    if node_id is None:
        failed = [r.node for r in node_runs if r.status == "error"]
        if not failed:
            raise ValueError(_("No node failed in run {id}.").format(id=run_id))
        node_id = failed[-1]
    if node_id not in {n["id"] for n in run.definition["nodes"]}:
        raise ValueError(_("The run has no node “{id}”.").format(id=node_id))
    ok, answer = await (run_fn or ask_claude)(explain_prompt(run, node_id, node_runs), model)
    if not ok:
        raise ValueError(_("Claude couldn't answer: {error}").format(error=answer))
    try:
        data = pipelines._parse_json(answer)
    except ValueError:
        return answer.strip(), None
    explanation = str(data.get("explanation", "")).strip() if isinstance(data, dict) else answer.strip()
    fixed = data.get("workflow") if isinstance(data, dict) else None
    if isinstance(fixed, dict):
        fixed.setdefault("name", run.pipeline)
        try:
            fixed = pipelines.validate(fixed)
        except ValueError as exc:
            explanation += "\n\n" + _("(Claude's fix isn't a valid workflow: {error})").format(error=exc)
            fixed = None
    else:
        fixed = None
    return explanation, fixed


def diff(old: dict | None, new: dict) -> str:
    """How the new workflow differs from the old one, line by line (the whole new one when there's no old)."""
    new_text = json.dumps(new, ensure_ascii=False, indent=2).splitlines()
    if old is None:
        return "\n".join(new_text)
    old_text = json.dumps(old, ensure_ascii=False, indent=2).splitlines()
    lines = list(difflib.unified_diff(old_text, new_text, "before", "after", lineterm="", n=2))
    return "\n".join(lines) if lines else _("(no change)")
