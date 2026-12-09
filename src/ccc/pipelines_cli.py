"""`ccc workflow …` — workflows (#222, ccc.pipelines) from the shell:
import / export / delete them, turn their schedule on and off, start a
run (the daemon runs it; --now runs it here), follow runs and what each
node did, and keep the secrets they use."""
from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
import time

from ccc import loops_cli, pipeline_install, pipeline_secrets, pipelines
from ccc.i18n import _
from ccc.models import PipelineStatus

WAIT_POLL_SECONDS = 2.0


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser("workflow", help=_("Workflows: your automations — AI, shell, HTTP, conditions"))
    sub = parser.add_subparsers(dest="workflow_command", required=True)
    sub.add_parser("list", help=_("Your workflows: on or off, triggers, next run, last run"))
    show = sub.add_parser("show", help=_("Everything a workflow does, node by node"))
    show.add_argument("name")
    imp = sub.add_parser("import", help=_("Show a workflow from a JSON file; save it with --yes"))
    imp.add_argument("path")
    imp.add_argument("--yes", action="store_true",
                     help=_("save it — after reading what it runs, where it connects and what it tells AI"))
    imp.add_argument("--replace", action="store_true", help=_("replace your workflow of the same name"))
    inst = sub.add_parser("install", help=_("Show the workflows of a git repository; install them (off) with --yes"))
    inst.add_argument("source", metavar="URL[#REF]", help=_("the repository's address, # a branch, tag or commit"))
    inst.add_argument("--path", default="", help=_("the folder in the repository with the workflows"))
    inst.add_argument("--yes", action="store_true",
                      help=_("install them — after reading what they run, where they connect and what they tell AI"))
    inst.add_argument("--replace", action="store_true", help=_("replace your workflows of the same names"))
    upd = sub.add_parser("update", help=_("Show what changed in a workflow's git repository; take it with --yes"))
    upd.add_argument("name")
    upd.add_argument("--yes", action="store_true", help=_("take the change — after reading it"))
    exp = sub.add_parser("export", help=_("Write a workflow to FOLDER/<name>.ccc-workflow.json"))
    exp.add_argument("name")
    exp.add_argument("folder")
    delete = sub.add_parser("delete", help=_("Delete a workflow (its runs stay in the history)"))
    delete.add_argument("name")
    for name, text in (("enable", _("Turn a workflow's schedule on")), ("disable", _("Turn a workflow's schedule off"))):
        sub.add_parser(name, help=text).add_argument("name")
    start = sub.add_parser("run", help=_("Start a workflow (the daemon runs it)"))
    start.add_argument("name")
    start.add_argument("--input", "-i", action="append", default=[], metavar="NAME=VALUE",
                       help=_("a value for one of its inputs (repeat for more)"))
    start.add_argument("--wait", action="store_true", help=_("wait until it ends; exit code 0 when it succeeded"))
    start.add_argument("--now", action="store_true",
                       help=_("run it here and now instead of in the daemon (shows each node as it ends)"))
    runs = sub.add_parser("runs", help=_("Runs, newest first"))
    runs.add_argument("name", nargs="?", default=None)
    runs.add_argument("--limit", type=int, default=20)
    log = sub.add_parser("log", help=_("A run's nodes: what each was given, gave back, or why it failed"))
    log.add_argument("run", type=int)
    stop = sub.add_parser("stop", help=_("Stop a run"))
    stop.add_argument("run", type=int)
    new = sub.add_parser("new", help=_("Claude writes a workflow from your words; save it with --yes"))
    new.add_argument("description")
    new.add_argument("--yes", action="store_true", help=_("save it — after reading what it does"))
    new.add_argument("--model", default="", help=_("the model that writes it (default: Claude Code's)"))
    change = sub.add_parser("change", help=_("Claude changes a workflow as you say; save it with --yes"))
    change.add_argument("name")
    change.add_argument("description")
    change.add_argument("--yes", action="store_true", help=_("save it — after reading what changes"))
    change.add_argument("--model", default="")
    explain = sub.add_parser("explain", help=_("Claude explains why a run failed (and fixes the workflow with --apply)"))
    explain.add_argument("run", type=int)
    explain.add_argument("--node", default=None, help=_("the node to look at (default: the one that failed)"))
    explain.add_argument("--apply", action="store_true", help=_("save the fix Claude proposes"))
    explain.add_argument("--model", default="")
    hook = sub.add_parser("webhook", help=_("A workflow's webhook: its address, and a new token with --new"))
    hook.add_argument("name")
    hook.add_argument("--new", action="store_true", help=_("make a new token (the old one stops working)"))
    for name, text in (("approve", _("Approve the step a run waits at")), ("reject", _("Reject it: the node fails"))):
        answer = sub.add_parser(name, help=text)
        answer.add_argument("run", type=int)
        answer.add_argument("--node", default=None, help=_("the approval node (default: the one that waits)"))
        answer.add_argument("--note", default="", help=_("a note (the node gives it back as .note)"))
    secrets = sub.add_parser("secrets", help=_("Secrets workflows use as {{secrets.NAME}} (names only are shown)"))
    secrets_sub = secrets.add_subparsers(dest="secrets_command", required=True)
    secrets_sub.add_parser("list", help=_("The secrets' names"))
    put = secrets_sub.add_parser("set", help=_("Save a secret (the value is asked for, or read from standard input)"))
    put.add_argument("secret")
    remove = secrets_sub.add_parser("remove", help=_("Remove a secret"))
    remove.add_argument("secret")


def _triggers(definition: dict) -> str:
    parts = [t["cron"] if t["type"] == "schedule" else pipelines.trigger_text(t) for t in definition["triggers"]]
    return ", ".join(parts) or _("none")


def _run_line(run) -> str:
    return (f"{run.id:>5}  {run.created_at:%Y-%m-%d %H:%M}  {run.pipeline:<24}  "
            f"{_(pipelines.TRIGGER_LABELS.get(run.trigger, run.trigger)):<12}  "
            f"{_(pipelines.STATUS_LABELS[run.status]):<10}  {run.error.splitlines()[0][:60] if run.error else ''}")


def _inputs(pairs: list[str]) -> dict[str, str]:
    values = {}
    for pair in pairs:
        name, sep, value = pair.partition("=")
        if not sep or not name:
            raise ValueError(_("An input is NAME=VALUE: {pair}").format(pair=pair))
        values[name] = value
    return values


def wait(storage, run_id: int, sleep=time.sleep) -> int:
    def ended() -> int | None:
        run = storage.find_pipeline_run(run_id)
        if run is None or run.status not in pipelines.FINISHED:
            return None
        print(_run_line(run))
        if run.error:
            print(run.error)
        return 0 if run.status == PipelineStatus.SUCCEEDED else 1

    return loops_cli.wait_for(ended, sleep, WAIT_POLL_SECONDS)


def _log(storage, run_id: int) -> None:
    run = storage.find_pipeline_run(run_id)
    if run is None:
        raise ValueError(_("No workflow run {id}.").format(id=run_id))
    print(_run_line(run))
    if run.input:
        print(_("Input: {values}").format(values=", ".join(f"{k}={v}" for k, v in run.input.items())))
    for node in storage.node_runs(run.id):
        retry = f" ({_('attempt {n}').format(n=node.attempt)})" if node.attempt > 1 else ""
        print(f"\n## {node.node} · {_(pipelines.KIND_LABELS.get(node.kind, node.kind))}{retry} — "
              f"{_(pipelines.NODE_STATUS_LABELS.get(node.status, node.status))}")
        if node.input:
            print(_("Given:"))
            print(node.input)
        if node.output:
            print(_("Gave back:"))
            print(node.output)
        if node.error:
            print(_("Error: {error}").format(error=node.error))
    if run.error:
        print(f"\n{run.error}")


def _run_here(storage, run) -> int:
    from ccc.notify import Notifier

    finished = asyncio.run(pipelines.execute(storage, run, pipelines.Executors(Notifier(storage))))
    _log(storage, finished.id)
    return 0 if finished.status == PipelineStatus.SUCCEEDED else 1


def _secrets(args) -> int:
    command = args.secrets_command
    if command == "list":
        names = pipeline_secrets.names()
        print("\n".join(names) if names else _("No secrets yet."))
        return 0
    if command == "set":
        pipeline_secrets.validate_name(args.secret)
        if sys.stdin.isatty():
            value = getpass.getpass(_("Value of {name}: ").format(name=args.secret))
        else:
            value = sys.stdin.read().rstrip("\n")
        pipeline_secrets.set_secret(args.secret, value)
        print(_("Secret {name} saved.").format(name=args.secret))
        return 0
    if command == "remove":
        if not pipeline_secrets.remove(args.secret):
            raise ValueError(_("No secret {name}.").format(name=args.secret))
        print(_("Secret {name} removed.").format(name=args.secret))
        return 0
    return 2


@loops_cli.command_runner
def run(storage, args: argparse.Namespace, sleep=time.sleep) -> int | None:
    command = args.workflow_command
    if command == "list":
        found = storage.list_pipelines()
        origins = storage.pipeline_origins()
        if not found:
            print(_("No workflows yet — import one: ccc workflow import FILE"))
        for pipeline in found:
            last = storage.list_pipeline_runs(pipeline.name, limit=1)
            state = _("on") if pipeline.enabled else _("off")
            when = f"{pipeline.next_run_at:%Y-%m-%d %H:%M}" if pipeline.next_run_at else "—"
            print(f"{pipeline.name:<24} {state:<8} {_triggers(pipeline.definition):<24} {_('next')} {when}  "
                  f"{_('last')} {_(pipelines.STATUS_LABELS[last[0].status]) if last else '—'}")
            print(f"    {pipelines.describe(pipeline.definition)}")
            origin = pipeline_install.origin_text(origins.get(pipeline.name))
            if origin:
                print("    " + _("from {origin}").format(origin=origin))
        return 0
    if command == "show":
        pipeline = storage.find_pipeline(args.name)
        if pipeline is None:
            raise ValueError(_("No workflow “{name}”.").format(name=args.name))
        print(pipelines.details(pipeline.definition))
        origin = pipeline_install.origin_text(storage.pipeline_origin(pipeline.name))
        if origin:
            print(_("Installed from {origin}").format(origin=origin))
        return 0
    if command == "import":
        definition = pipelines.read_definition(args.path)
        print(pipelines.describe(definition))
        print(pipelines.details(definition))
        if not args.yes:
            print(_("Not saved. A workflow runs commands on this machine, connects to the addresses above and tells "
                    "AI what to do, with full permissions — read the above; save it with --yes."))
            return 1
        if storage.find_pipeline(definition["name"]) is not None and not args.replace:
            raise ValueError(_("You have a workflow “{name}” already: --replace to overwrite it.").format(
                name=definition["name"]))
        pipelines.save(storage, definition)
        print(_("Workflow “{name}” saved.").format(name=definition["name"]))
        return 0
    if command == "install":
        return _install(storage, args)
    if command == "update":
        return _update(storage, args)
    if command == "export":
        print(_("Exported to {path}").format(path=pipelines.export(storage, args.name, args.folder)))
        return 0
    if command == "delete":
        if not storage.delete_pipeline(args.name):
            raise ValueError(_("No workflow “{name}”.").format(name=args.name))
        print(_("Workflow “{name}” deleted.").format(name=args.name))
        return 0
    if command in ("enable", "disable"):
        if not pipelines.set_enabled(storage, args.name, command == "enable"):
            raise ValueError(_("No workflow “{name}”.").format(name=args.name))
        print(_("Its schedule is on.") if command == "enable" else _("Its schedule is off."))
        return 0
    if command == "run":
        started = pipelines.start(storage, args.name, _inputs(args.input), here=args.now)
        if args.now:
            return _run_here(storage, started)
        print(_("Run {id} queued — the daemon starts it.").format(id=started.id))
        return wait(storage, started.id, sleep) if args.wait else 0
    if command == "runs":
        found = storage.list_pipeline_runs(args.name, limit=args.limit)
        print("\n".join(_run_line(r) for r in found) if found else _("No runs yet."))
        return 0
    if command == "log":
        _log(storage, args.run)
        return 0
    if command == "stop":
        if not pipelines.stop(storage, args.run):
            raise ValueError(_("Run {id} isn't running.").format(id=args.run))
        print(_("Run {id} stops.").format(id=args.run))
        return 0
    if command == "secrets":
        return _secrets(args)
    if command in ("new", "change"):
        return _build(storage, args)
    if command == "webhook":
        return _webhook(storage, args)
    if command in ("approve", "reject"):
        node = pipelines.answer(storage, args.run, command == "approve", args.note, args.node)
        if node is None:
            raise ValueError(_("Nothing waits for an answer in run {id}.").format(id=args.run))
        print(_("Approved — the run goes on.") if command == "approve" else _("Rejected — the node fails."))
        return 0
    if command == "explain":
        return _explain(storage, args)
    return None


def _confirmed(yes: bool, question: str) -> bool:
    """--yes, or asked here when a person is at the terminal."""
    if yes:
        return True
    if not sys.stdin.isatty():
        return False
    return input(question + " [y/N] ").strip().lower() in ("y", "yes", "a", "ano")


def _install(storage, args) -> int:
    url, ref = pipeline_install.split_source(args.source)
    source = pipeline_install.fetch(url, ref, args.path)
    print(pipeline_install.describe_source(source))
    found = pipeline_install.workflows(source)
    if not found:
        raise ValueError(_("No workflow in {url} — a repository keeps them as JSON files in its top folder or in "
                           "workflows/ (or say where with --path).").format(url=url))
    taken = pipeline_install.conflicts(storage, source)
    if taken and not args.replace:
        raise ValueError(_("You have workflows called {names} already: --replace to overwrite them.").format(
            names=", ".join(taken)))
    print()
    if not _confirmed(args.yes, _("Install {n} workflow(s), off?").format(n=len(found))):
        print(_("Not installed. A workflow runs commands on this machine, connects to the addresses above and "
                "tells AI what to do, with full permissions — read the above; install with --yes."))
        return 1
    names = pipeline_install.install(storage, source)
    print(_("Installed: {names}. A new one is off: turn it on with ccc workflow enable NAME.").format(
        names=", ".join(f"{n} ({_('on') if storage.find_pipeline(n).enabled else _('off')})" for n in names)))
    missing = sorted({m for one in found for m in pipeline_install.missing_secrets(one.definition)})
    if missing:
        print(_("They need secrets you haven't set: {names} — ccc workflow secrets set NAME.").format(
            names=", ".join(missing)))
    return 0


def _update(storage, args) -> int:
    update = pipeline_install.check_update(storage, args.name)
    if update.definition is None:
        raise ValueError(update.error)
    if not update.diff:
        print(_("“{name}” is up to date ({commit}).").format(name=args.name, commit=update.source.commit[:12]))
        if update.source.commit != update.origin["commit"]:
            pipeline_install.apply_update(storage, update)
        return 0
    print(update.diff)
    missing = pipeline_install.missing_secrets(update.definition)
    if missing:
        print(_("It needs secrets you haven't set: {names} — ccc workflow secrets set NAME.").format(
            names=", ".join(missing)))
    print()
    if not _confirmed(args.yes, _("Take this change?")):
        print(_("Not changed: read the above; take it with --yes."))
        return 1
    pipeline_install.apply_update(storage, update)
    print(_("“{name}” updated to {commit}.").format(name=args.name, commit=update.source.commit[:12]))
    return 0


def _webhook(storage, args) -> int:
    from ccc import api, pipeline_events

    path = f"/api/v1/hooks/{args.name}"
    if args.new or not pipeline_events.has_webhook_token(storage, args.name):
        token = pipeline_events.new_webhook_token(storage, args.name)
        print(_("Token (shown only now): {token}").format(token=token))
    else:
        if storage.find_pipeline(args.name) is None:
            raise ValueError(_("No workflow “{name}”.").format(name=args.name))
        token = None
        print(_("It has a token already (only its hash is kept) — --new makes a new one."))
    print(_("Address: POST http://127.0.0.1:{port}{path} (ccc's API; on the tailnet through tailscale serve)").format(
        port=api.DEFAULT_PORT, path=path))
    print(_("Send the token as the X-CCC-Token header or ?token=…; the body (JSON) is {{event.body}}."))
    if token:
        print(f"curl -X POST -H 'X-CCC-Token: {token}' -H 'Content-Type: application/json' "
              f"-d '{{}}' http://127.0.0.1:{api.DEFAULT_PORT}{path}")
    return 0


def _build(storage, args) -> int:
    from ccc import pipeline_builder

    existing = None
    if args.workflow_command == "change":
        pipeline = storage.find_pipeline(args.name)
        if pipeline is None:
            raise ValueError(_("No workflow “{name}”.").format(name=args.name))
        existing = pipeline.definition
    print(_("Claude is writing the workflow…"), flush=True)
    proposed = asyncio.run(pipeline_builder.propose(args.description, existing, args.model))
    if existing is not None:
        proposed["name"] = existing["name"]
    print(pipeline_builder.diff(existing, proposed) if existing else pipelines.details(proposed))
    if not args.yes:
        print(_("Not saved — read the above; run it again with --yes to save it (Claude may write it differently "
                "the next time: `ccc workflow import` a file to keep exactly this one)."))
        return 1
    if existing is None and storage.find_pipeline(proposed["name"]) is not None:
        raise ValueError(_("You have a workflow “{name}” already.").format(name=proposed["name"]))
    pipelines.save(storage, proposed)
    print(_("Workflow “{name}” saved.").format(name=proposed["name"]))
    return 0


def _explain(storage, args) -> int:
    from ccc import pipeline_builder

    print(_("Claude is looking at the run…"), flush=True)
    explanation, fixed = asyncio.run(pipeline_builder.explain(storage, args.run, args.node, args.model))
    print(explanation)
    if fixed is None:
        return 0
    run = storage.find_pipeline_run(args.run)
    current = storage.find_pipeline(run.pipeline)
    print("\n" + _("The fix:"))
    print(pipeline_builder.diff(current.definition if current else run.definition, fixed))
    if not args.apply:
        print(_("Not saved — --apply saves the fix."))
        return 0
    fixed["name"] = run.pipeline
    pipelines.save(storage, fixed)
    print(_("Workflow “{name}” saved.").format(name=run.pipeline))
    return 0
