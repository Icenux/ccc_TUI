"""Events of ccc itself that start workflows (#415): a workflow with the trigger
{"type": "ccc", "on": "worktree.created"} runs when ccc does that.

`emit(storage, name, data)` is called where ccc already does the thing (the storage, the orchestrator, the
permission server, the daemon): it adds a row to the database (ccc_events) — only while a workflow that is on
has a `ccc` trigger, so nothing is kept for nobody. Whichever process emits it (the TUI, `ccc conversation`,
the API, the daemon), the daemon reads the new rows (pipeline_events.check_ccc) and starts the workflows whose
trigger matches, with the event's data as {{event.…}}.

Loops: an event raised while a workflow runs carries the chain of workflows that led to it — in the daemon's
own process (a context variable set while a run executes) and in the programs a run starts (CCC_WORKFLOW_CHAIN
in their environment: a Shell node's `ccc conversation new`, an AI node's agent). Such an event never starts
a workflow of its own chain, and no chain gets longer than pipelines.MAX_DEPTH. What the chain can't follow (a
task a workflow put into a conversation that then fails) is held by a limit: one workflow starts at most
PER_MINUTE runs a minute from ccc's events."""
from __future__ import annotations

import contextvars
import logging
import os
import re

logger = logging.getLogger(__name__)

# name → what {{event.…}} holds (for the help, `describe` and the AI builder)
EVENTS: dict[str, str] = {
    "conversation.created": "conversation_id, conversation, folder, mode, account, parent_id",
    "conversation.archived": "conversation_id, conversation, folder",
    "conversation.deleted": "conversation_id, conversation, folder",
    "approval.waiting": "conversation_id, conversation, folder, request_id, tool, input",
    "limit.hit": "conversation_id, conversation, folder, window, reset_at, waits",
    "limit.reset": "conversation_id, conversation, folder",
    "account.switched": "conversation_id, conversation, folder, from, to, reason",
    "task.failed": "conversation_id, conversation, folder, item_id, prompt, error",
    "worktree.created": "path, branch, repo, conversation_id, conversation",
    "worktree.removed": "path, branch, repo, conversation_id, conversation",
    "tile.state": "tile, board_id, board, folder, state, previous, agent",
    "notification": "id, category, text",
    "ccc.started": "version",
    "ccc.updated": "version, previous",
}
GROUPS = sorted({name.split(".")[0] for name in EVENTS})
CHAIN_ENV = "CCC_WORKFLOW_CHAIN"
PER_MINUTE = 20  # runs one workflow may start from ccc's events in a minute
KEEP = 1000  # newest events kept in the database
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

_chain: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar("ccc_workflow_chain", default=())


def valid_on(value: str) -> bool:
    """An event's name, or a group of them ("conversation.*", "*")."""
    return value in EVENTS or value == "*" or (value.endswith(".*") and value[:-2] in GROUPS)


def matches(on: list[str], name: str) -> bool:
    return any(o == name or o == "*" or (o.endswith(".*") and name.startswith(o[:-1])) for o in on)


# --- the chain of workflows an event comes from --------------------------------------------------------


def chain() -> list[str]:
    """The workflows that led here: this process's running workflow, else CCC_WORKFLOW_CHAIN."""
    inside = list(_chain.get())
    if inside:
        return inside
    raw = os.environ.get(CHAIN_ENV, "")
    return [name for name in raw.split(",") if _NAME.match(name)]


def set_chain(names: list[str]) -> contextvars.Token:
    """While a run executes (pipelines.execute): what it emits comes from `names`."""
    return _chain.set(tuple(names))


def reset_chain(token: contextvars.Token) -> None:
    _chain.reset(token)


def chain_env(env: dict | None = None) -> dict[str, str]:
    """The environment of a program a run starts (None: this process's), with the chain in it."""
    names = chain()
    out = dict(os.environ if env is None else env)
    if names:
        out[CHAIN_ENV] = ",".join(names)
    return out


# --- raising one ---------------------------------------------------------------------------------------


def emit(storage, name: str, data: dict | None = None) -> None:
    """ccc did `name`. Never fails what called it: an event that can't be kept is logged and lost."""
    if name not in EVENTS:
        raise ValueError(f"unknown ccc event {name}")
    try:
        storage.add_ccc_event(name, data or {}, chain())
    except Exception:  # noqa: BLE001 — a workflow's event must not break what ccc was doing
        logger.warning("ccc event %s was not kept", name, exc_info=True)


def conversation_data(queue) -> dict:
    """What every conversation.* / approval / limit / task event says of its conversation."""
    return {"conversation_id": queue.id, "conversation": queue.name, "folder": queue.project_path}


def listened(storage, name: str) -> bool:
    """A workflow that is on waits for `name` — what the daemon looks at only then (a shell tile's agent)."""
    for pipeline in storage.list_pipelines():
        if pipeline.enabled and any(t["type"] == "ccc" and matches(t["on"], name)
                                    for t in pipeline.definition["triggers"]):
            return True
    return False


# --- what only the daemon sees -------------------------------------------------------------------------

VERSION_KEY = "ccc_events_version"


def daemon_started(storage, version: str) -> None:
    """ccc.started — and ccc.updated when the version differs from the one the daemon last ran."""
    try:
        previous = storage.get_setting(VERSION_KEY)
        if previous != version:
            storage.set_setting(VERSION_KEY, version)
    except Exception:  # noqa: BLE001 — the daemon starts anyway
        logger.warning("the version ccc ran last can't be read", exc_info=True)
        previous = None
    emit(storage, "ccc.started", {"version": version})
    if previous and previous != version:
        emit(storage, "ccc.updated", {"version": version, "previous": previous})


class Watcher:
    """What changes without ccc doing it, seen by the daemon (events_loop): a conversation's worktree that is
    gone (worktree.removed — removed by hand or by `git worktree remove`), and the state of the agent in a
    board's shell tile (tile.state, tile_agents). The first look only remembers."""

    def __init__(self):
        self.worktrees: dict[str, dict] | None = None
        self.tiles: dict[int, str] | None = None

    def tick(self, storage) -> None:
        self.check_worktrees(storage)
        self.check_tiles(storage)

    def check_worktrees(self, storage) -> None:
        from ccc import gitops

        marker = f"/{gitops.WORKTREES_DIR.as_posix()}/"
        now: dict[str, dict] = {}
        for queue in storage.list_queues():
            path = queue.project_path or ""
            if marker in path and os.path.isdir(path):
                repo, _sep, slug = path.partition(marker)
                now[path] = {"path": path, "branch": f"worktree-{slug.strip('/')}", "repo": repo,
                             "conversation_id": queue.id, "conversation": queue.name}
        if self.worktrees is not None:
            alive = {q.project_path for q in storage.list_queues()}
            for path, data in self.worktrees.items():
                if path not in now and path in alive:  # the conversation is there, its folder is not
                    emit(storage, "worktree.removed", data)
        self.worktrees = now

    def check_tiles(self, storage) -> None:
        if not listened(storage, "tile.state"):
            self.tiles = None
            return
        from ccc import tile_cli

        rows = [row for row in tile_cli.tiles(storage) if row["kind"] == "shell"]
        now = {row["id"]: (row["agent"]["state"] if row["agent"] else "none") for row in rows}
        if self.tiles is not None:
            for row in rows:
                before, after = self.tiles.get(row["id"]), now[row["id"]]
                if before is not None and before != after:
                    emit(storage, "tile.state", {
                        "tile": row["id"], "board_id": row["board"], "board": row["board_name"],
                        "folder": row["folder"] or "", "state": after, "previous": before,
                        "agent": row["agent"]["name"] if row["agent"] else ""})
        self.tiles = now
