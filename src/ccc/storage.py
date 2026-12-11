from __future__ import annotations

import json
import logging
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path

from ccc.i18n import _
from ccc.models import (
    Board,
    BoardTile,
    Device,
    DeliveryMode,
    Goal,
    GoalPhase,
    GoalStatus,
    ItemStatus,
    NodeRun,
    PermissionRequest,
    Pipeline,
    PipelineRun,
    PipelineStatus,
    PromptRun,
    Queue,
    QueueItem,
    QueueStatus,
    Review,
    ReviewStatus,
    Routine,
    RoutineTarget,
    RunStatus,
    Verdict,
    WorkflowEvent,
    WorkflowRun,
    WorkflowStatus,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS queues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    project_path TEXT NOT NULL,
    session_id TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'idle',
    next_retry_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    always_resume INTEGER NOT NULL DEFAULT 0,
    delivery_mode TEXT NOT NULL DEFAULT 'headless',
    launch_flags TEXT,
    first_run_flags TEXT,
    auto_continue INTEGER NOT NULL DEFAULT 1,
    paused INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    last_seen_at TEXT,
    remote_control_url TEXT,
    live_busy INTEGER NOT NULL DEFAULT 0,
    live_finished_at TEXT,
    profile TEXT NOT NULL DEFAULT '',
    context_percent REAL,
    context_tokens INTEGER,
    context_window INTEGER,
    context_model TEXT
);

CREATE TABLE IF NOT EXISTS queue_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id INTEGER NOT NULL REFERENCES queues(id),
    prompt_text TEXT NOT NULL,
    position INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    added_at TEXT NOT NULL,
    continue_on_retry INTEGER NOT NULL DEFAULT 0,
    not_before TEXT
);

-- Prompts queued on a schedule (ccc.routines). queue_id is the routine's
-- conversation; target 'fresh' starts a new conversation per run.
CREATE TABLE IF NOT EXISTS routines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id INTEGER NOT NULL REFERENCES queues(id),
    name TEXT NOT NULL,
    prompt_text TEXT NOT NULL,
    schedule_kind TEXT NOT NULL,
    schedule_value TEXT NOT NULL,
    cron TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT 'same',
    enabled INTEGER NOT NULL DEFAULT 1,
    next_run_at TEXT,
    last_run_at TEXT,
    last_status TEXT NOT NULL DEFAULT '',
    skipped INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

-- Fresh-context reviews of a conversation's changes (ccc.reviews).
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id INTEGER NOT NULL REFERENCES queues(id),
    status TEXT NOT NULL DEFAULT 'pending',
    instructions TEXT NOT NULL DEFAULT '',
    until_pass INTEGER NOT NULL DEFAULT 0,
    round INTEGER NOT NULL DEFAULT 1,
    max_rounds INTEGER NOT NULL DEFAULT 1,
    loop_id INTEGER,
    scope TEXT NOT NULL DEFAULT '',
    base_run_id INTEGER NOT NULL DEFAULT 0,
    last_run_id INTEGER NOT NULL DEFAULT 0,
    verdict TEXT,
    report TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    fix_item_id INTEGER,
    not_before TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT
);

-- Goal loops (ccc.goals): rounds of work, a check and a review each.
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id INTEGER NOT NULL REFERENCES queues(id),
    goal TEXT NOT NULL,
    check_command TEXT NOT NULL DEFAULT '',
    max_rounds INTEGER NOT NULL DEFAULT 5,
    round INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'running',
    phase TEXT NOT NULL DEFAULT 'coding',
    item_id INTEGER,
    review_id INTEGER,
    base_run_id INTEGER NOT NULL DEFAULT 0,
    last_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    finished_at TEXT
);

-- Multi-agent workflows (ccc.workflows): your templates, runs, step history.
CREATE TABLE IF NOT EXISTS workflow_templates (
    name TEXT PRIMARY KEY,
    definition TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id INTEGER NOT NULL REFERENCES queues(id),
    name TEXT NOT NULL,
    template TEXT NOT NULL,
    task TEXT NOT NULL,
    check_command TEXT NOT NULL DEFAULT '',
    max_rounds INTEGER NOT NULL DEFAULT 3,
    status TEXT NOT NULL DEFAULT 'running',
    step INTEGER NOT NULL DEFAULT 0,
    round INTEGER NOT NULL DEFAULT 1,
    base_run_id INTEGER NOT NULL DEFAULT 0,
    item_id INTEGER,
    plan TEXT NOT NULL DEFAULT '',
    findings TEXT NOT NULL DEFAULT '',
    last_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS workflow_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES workflow_runs(id),
    step INTEGER NOT NULL,
    round INTEGER NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    verdict TEXT NOT NULL DEFAULT '',
    output TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

-- Workflows (ccc.pipelines, #222): definitions, runs and what each node did.
CREATE TABLE IF NOT EXISTS pipelines (
    name TEXT PRIMARY KEY,
    definition TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    next_run_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline TEXT NOT NULL,
    definition TEXT NOT NULL,
    trigger TEXT NOT NULL,
    input TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued',
    error TEXT NOT NULL DEFAULT '',
    resume TEXT NOT NULL DEFAULT '{}',
    event TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS pipeline_runs_by_pipeline ON pipeline_runs (pipeline, id);

-- What each event trigger of a workflow saw last (ccc.pipeline_events; trigger -1: its webhook token's hash).
CREATE TABLE IF NOT EXISTS pipeline_trigger_state (
    pipeline TEXT NOT NULL,
    trigger INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (pipeline, trigger)
);

-- Events of ccc itself (#415, ccc.ccc_events): what happened, for the workflows with a `ccc` trigger.
CREATE TABLE IF NOT EXISTS ccc_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}',
    chain TEXT NOT NULL DEFAULT '[]',
    at TEXT NOT NULL
);

-- Where a workflow was installed from (#415, ccc workflow install): its git repository, ref, path and commit.
CREATE TABLE IF NOT EXISTS pipeline_origins (
    pipeline TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    ref TEXT NOT NULL DEFAULT '',
    path TEXT NOT NULL DEFAULT '',
    file TEXT NOT NULL DEFAULT '',
    commit_sha TEXT NOT NULL DEFAULT '',
    installed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pipeline_node_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES pipeline_runs(id),
    node TEXT NOT NULL,
    kind TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    input TEXT NOT NULL DEFAULT '',
    output TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS permission_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id INTEGER NOT NULL,
    tool_name TEXT NOT NULL,
    input_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    decided_at TEXT
);

CREATE TABLE IF NOT EXISTS permission_allow (
    queue_id INTEGER NOT NULL,
    tool_name TEXT NOT NULL,
    PRIMARY KEY (queue_id, tool_name)
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prompt_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id INTEGER NOT NULL REFERENCES queues(id),
    queue_item_id INTEGER,
    prompt_text TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    cost_usd REAL NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_creation_tokens INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    num_turns INTEGER NOT NULL DEFAULT 0,
    result_text TEXT,
    error_text TEXT,
    git_commit TEXT,
    git_note TEXT
);

CREATE TABLE IF NOT EXISTS run_model_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_run_id INTEGER NOT NULL REFERENCES prompt_runs(id),
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_creation_tokens INTEGER NOT NULL DEFAULT 0
);

-- Name of a deleted conversation, so its token history (kept in
-- prompt_runs / run_model_usage / session_usage) still has a label.
CREATE TABLE IF NOT EXISTS deleted_queues (
    queue_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    project_path TEXT NOT NULL,
    deleted_at TEXT NOT NULL
);

-- Token usage of interactive (remote-control) sessions, read from their
-- transcripts by session_usage.UsageCollector: one row per model reply.
CREATE TABLE IF NOT EXISTS session_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id INTEGER NOT NULL REFERENCES queues(id),
    message_id TEXT NOT NULL,
    model TEXT NOT NULL,
    at TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_creation_tokens INTEGER NOT NULL DEFAULT 0,
    UNIQUE (queue_id, message_id)
);

-- The group a conversation was put into in the list (ccc.groups); none =
-- its project's. A table of its own so the migration is just this table:
-- an older ccc ignores it, DROP TABLE takes the database back.
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    token_sha256 TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_seen_at TEXT,
    last_ip TEXT NOT NULL DEFAULT ''
);

-- What a device may reach through the API (ccc.device_rights, #364); no row = everything (admin).
-- Kept apart so an older ccc ignores it. The lists are JSON.
CREATE TABLE IF NOT EXISTS device_rights (
    device_id INTEGER PRIMARY KEY,
    restricted INTEGER NOT NULL DEFAULT 0,
    folders TEXT NOT NULL DEFAULT '[]',
    conversations TEXT NOT NULL DEFAULT '[]',
    accounts TEXT NOT NULL DEFAULT '[]',
    can_create INTEGER NOT NULL DEFAULT 0
);

-- What the API's devices did (ccc.api_audit): kept apart so an older ccc ignores it.
CREATE TABLE IF NOT EXISTS api_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    device_id INTEGER,
    device_name TEXT NOT NULL DEFAULT '',
    ip TEXT NOT NULL DEFAULT '',
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    status INTEGER NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);

-- ccc's own notifications (#268): what the daemon told Telegram / Discord, kept for the TUI's Notifications
-- view, the desktop and the terminal you are logged in from. Kept apart so an older ccc ignores it.
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    read INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS conversation_groups (
    queue_id INTEGER PRIMARY KEY REFERENCES queues(id),
    name TEXT NOT NULL
);

-- Boards (#264, ccc.boards): several conversations and shells side by side.
-- A conversation is on one board at most (queue_id UNIQUE) and is then not
-- listed in Conversations. AUTOINCREMENT: a tile id is never used again (a
-- shell tile's tmux session is named after it).
CREATE TABLE IF NOT EXISTS boards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    preset INTEGER NOT NULL DEFAULT 2,
    shape TEXT,
    is_open INTEGER NOT NULL DEFAULT 0,
    position INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS board_tiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    board_id INTEGER NOT NULL REFERENCES boards(id),
    position INTEGER NOT NULL,
    queue_id INTEGER UNIQUE REFERENCES queues(id),
    folder TEXT
);

-- What agents asked of ccc from the command line (#411, ccc.agent_calls): who, what, of which conversation / tile.
CREATE TABLE IF NOT EXISTS agent_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    caller_queue_id INTEGER,
    caller TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    queue_id INTEGER,
    tile_id INTEGER,
    detail TEXT NOT NULL DEFAULT ''
);
"""


_TOKEN_COLUMNS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")


def _tokens(alias: str = "") -> str:
    """SQL for all the tokens of a row: the four kinds added up (`alias`: the table's, with its dot)."""
    return " + ".join(f"{alias}{column}" for column in _TOKEN_COLUMNS)


def _token_rows(runs_where: str = "", replies_where: str = "") -> str:
    """SQL for every use of tokens ccc knows of, as rows (day, queue_id, model, t): headless runs per model
    (a run without a per-model breakdown as "unknown") and the replies of interactive sessions. The one
    source of token numbers, so a conversation's total and the sum of its days always agree. The filters
    go on prompt_runs `r` and on session_usage."""
    return (
        f" SELECT substr(r.started_at, 1, 10) AS day, r.queue_id AS queue_id, m.model AS model, {_tokens('m.')} AS t"
        f" FROM run_model_usage m JOIN prompt_runs r ON r.id = m.prompt_run_id{runs_where}"
        " UNION ALL"
        f" SELECT substr(r.started_at, 1, 10), r.queue_id, 'unknown', {_tokens('r.')} FROM prompt_runs r"
        f" WHERE NOT EXISTS (SELECT 1 FROM run_model_usage m WHERE m.prompt_run_id = r.id){runs_where.replace(' WHERE ', ' AND ', 1)}"
        " UNION ALL"
        f" SELECT substr(at, 1, 10), queue_id, model, {_tokens()} FROM session_usage{replies_where}"
    )


def _dump_flags(flags: list[str] | None) -> str | None:
    return json.dumps(flags) if flags is not None else None


def make_private(db_path: str | Path) -> None:
    """The database holds the devices' token fingerprints, the Telegram token and Discord webhook, and every
    conversation: only its owner may read it (#160). Also its journal files, when there are any."""
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            os.chmod(f"{db_path}{suffix}", 0o600)
        except OSError:
            pass  # not there (or not ours): nothing to tighten


logger = logging.getLogger(__name__)


class ArchivedConversationError(ValueError):
    """A task or message was meant for a conversation that sits in the Archive."""


class Storage:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        with closing(self._connect()) as conn:
            conn.executescript(SCHEMA)
            conn.commit()
            self._migrate_queues_unique_key(conn)
            self._migrate_add_always_resume_column(conn)
            self._migrate_api_token_to_device(conn)
            self._migrate_devices_history(conn)
            self._migrate_live_session_flags(conn)
            # Workflow runs started again from a node (#394) carry what they take over.
            self._add_column(conn, "pipeline_runs", "resume", "TEXT NOT NULL DEFAULT '{}'")
            # What started a run (#396): the webhook's body, the new issue, the file that changed…
            self._add_column(conn, "pipeline_runs", "event", "TEXT NOT NULL DEFAULT '{}'")
            # What ran in a board's shell tile (#412, ccc.tile_resume): JSON, NULL = nothing to offer.
            self._add_column(conn, "board_tiles", "resume", "TEXT")
            # A conversation an agent started (#411): the conversation it came from, and how many agents deep.
            self._add_column(conn, "queues", "parent_id", "INTEGER")
            self._add_column(conn, "queues", "agent_depth", "INTEGER NOT NULL DEFAULT 0")
            # Moving a conversation to another account (#416): the switch asked for, and whether ccc may do it by
            # itself at a usage limit (NULL: as Settings says).
            self._add_column(conn, "queues", "switch_to", "TEXT")
            self._add_column(conn, "queues", "switch_account", "INTEGER")
        make_private(self.db_path)


    @staticmethod
    def _add_column(conn: sqlite3.Connection, table: str, column: str, declaration: str) -> bool:
        """ALTER TABLE … ADD COLUMN, a no-op when the column is there already. The list of columns the caller
        read may be stale: after an upgrade the daemon, the TUI and the API start at once on the old file and
        each wants to add the same columns — the second one must not fall over "duplicate column name".
        True when this call added it."""
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc).lower():
                raise
            return False
        conn.commit()
        return True

    def _migrate_devices_history(self, conn: sqlite3.Connection) -> None:
        """Signing a device out keeps its row (history) instead of deleting it.
        Only adds two columns, so an older ccc still runs on the same file
        (it would just list the signed-out rows too, with their dead tokens)."""
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(devices)")}
        if "revoked_at" not in columns:
            self._add_column(conn, "devices", "revoked_at", "TEXT")
        if "revoked_by" not in columns:
            self._add_column(conn, "devices", "revoked_by", "TEXT NOT NULL DEFAULT ''")

    def _migrate_live_session_flags(self, conn: sqlite3.Connection) -> None:
        """Live sessions attached before ccc recorded "permission mode unknown" for them have no launch flags
        (NULL) — which everything else reads as a legacy conversation that runs with every permission skipped
        (gitops.claude_can_run_commands): ccc would run git, a goal's check command or @mentions there on the
        word of whoever attached the session. Give them the empty list attach_to_session() writes now; a live
        session is never taken for a bypass conversation. Only writes when there is such a row."""
        where = "delivery_mode = ? AND launch_flags IS NULL"
        if conn.execute(f"SELECT 1 FROM queues WHERE {where} LIMIT 1", (DeliveryMode.LIVE_TERMINAL.value,)).fetchone():
            conn.execute(f"UPDATE queues SET launch_flags = '[]' WHERE {where}", (DeliveryMode.LIVE_TERMINAL.value,))
            conn.commit()

    def _migrate_api_token_to_device(self, conn: sqlite3.Connection) -> None:
        """The single API token of before devices existed becomes a device,
        so the phone that has it stays signed in."""
        row = conn.execute("SELECT value FROM settings WHERE key = 'api_token_sha256'").fetchone()
        if row is None:
            return
        conn.execute(
            "INSERT OR IGNORE INTO devices (name, token_sha256, created_at) VALUES (?, ?, ?)",
            ("Original token", row["value"], datetime.now().isoformat()),
        )
        conn.execute("DELETE FROM settings WHERE key = 'api_token_sha256'")
        conn.commit()

    def _migrate_queues_unique_key(self, conn: sqlite3.Connection) -> None:
        """One-time migration: older databases had UNIQUE on project_path
        (one queue per directory). Multiple live Claude Code sessions can
        share a cwd, so the real identity is session_id — move the UNIQUE
        constraint there. SQLite can't drop a column constraint in place,
        so this rebuilds the table (id values, and therefore every
        queue_items/prompt_runs foreign key, are preserved exactly)."""
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='queues'"
        ).fetchone()
        if row is None or "project_path TEXT NOT NULL UNIQUE" not in row[0]:
            return  # already migrated (or a brand-new DB, already correct)
        try:
            self._rebuild_queues_for_unique_session(conn)
        except sqlite3.OperationalError:
            # Two processes opening the old file at once: the other one rebuilt the table while this one waited
            # for its lock, and the rebuild no longer fits what is there. Nothing of it is kept (one
            # transaction); fine when the table is the new one by now, an error like any other when not.
            conn.rollback()
            row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='queues'").fetchone()
            if row is None or "project_path TEXT NOT NULL UNIQUE" in row[0]:
                raise

    @staticmethod
    def _rebuild_queues_for_unique_session(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            BEGIN IMMEDIATE;
            ALTER TABLE queues RENAME TO queues_old_migration;
            CREATE TABLE queues (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                project_path TEXT NOT NULL,
                session_id TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'idle',
                next_retry_at TEXT,
                last_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO queues SELECT * FROM queues_old_migration;
            DROP TABLE queues_old_migration;
            COMMIT;
            """
        )

    def _migrate_add_always_resume_column(self, conn: sqlite3.Connection) -> None:
        add = self._add_column
        columns = {row[1] for row in conn.execute("PRAGMA table_info(queues)").fetchall()}
        if "always_resume" not in columns:
            add(conn, "queues", "always_resume", "INTEGER NOT NULL DEFAULT 0")
        if "delivery_mode" not in columns:
            add(conn, "queues", "delivery_mode", "TEXT NOT NULL DEFAULT 'headless'")
        for column in ("launch_flags", "first_run_flags"):
            if column not in columns:
                add(conn, "queues", column, "TEXT")
        if "remote_control_url" not in columns:
            add(conn, "queues", "remote_control_url", "TEXT")
        if "last_seen_at" not in columns and add(conn, "queues", "last_seen_at", "TEXT"):
            # Existing conversations start as seen — otherwise every old one
            # would show the "new reply" marker after upgrading. (Only by the
            # process that added the column: another one's would mark replies of since then as seen.)
            conn.execute("UPDATE queues SET last_seen_at = ?", (datetime.now().isoformat(),))
            conn.commit()
        if "profile" not in columns:
            add(conn, "queues", "profile", "TEXT NOT NULL DEFAULT ''")
        for column, default in (("auto_continue", 1), ("paused", 0), ("archived", 0)):
            if column not in columns:
                add(conn, "queues", column, f"INTEGER NOT NULL DEFAULT {default}")
        run_columns = {row[1] for row in conn.execute("PRAGMA table_info(prompt_runs)").fetchall()}
        for column in ("git_commit", "git_note"):
            if column not in run_columns:
                add(conn, "prompt_runs", column, "TEXT")
        if "review_id" not in run_columns:
            add(conn, "prompt_runs", "review_id", "INTEGER")
        # The revert feature is gone: drop its column (SQLite 3.35+; an older one keeps the unused column).
        if "reverted_by" in run_columns and sqlite3.sqlite_version_info >= (3, 35, 0):
            try:
                conn.execute("ALTER TABLE prompt_runs DROP COLUMN reverted_by")
                conn.commit()
            except sqlite3.OperationalError as exc:
                if "no such column" not in str(exc).lower():  # another process dropped it meanwhile
                    raise
        if "workflow_run_id" not in run_columns:
            add(conn, "prompt_runs", "workflow_run_id", "INTEGER")
        item_columns = {row[1] for row in conn.execute("PRAGMA table_info(queue_items)").fetchall()}
        if "not_before" not in item_columns:
            add(conn, "queue_items", "not_before", "TEXT")
        if "continue_on_retry" not in item_columns:
            add(conn, "queue_items", "continue_on_retry", "INTEGER NOT NULL DEFAULT 0")
        # Which routine queued an item / started a conversation (ccc.routines).
        if "routine_id" not in item_columns:
            add(conn, "queue_items", "routine_id", "INTEGER")
        if "model" not in item_columns:
            add(conn, "queue_items", "model", "TEXT")
        review_columns = {row[1] for row in conn.execute("PRAGMA table_info(reviews)").fetchall()}
        for column, kind in (("goal_id", "INTEGER"), ("model", "TEXT")):
            if column not in review_columns:
                add(conn, "reviews", column, kind)
        if "routine_id" not in columns:
            add(conn, "queues", "routine_id", "INTEGER")
        for column, kind in (("live_busy", "INTEGER NOT NULL DEFAULT 0"), ("live_finished_at", "TEXT"),
                             ("context_percent", "REAL"), ("context_tokens", "INTEGER"),
                             ("context_window", "INTEGER"), ("context_model", "TEXT")):
            if column not in columns:
                add(conn, "queues", column, kind)
        # The process (ccc's MCP server) that waits for the answer to a tool approval — see
        # cancel_orphaned_permission_requests.
        request_columns = {row[1] for row in conn.execute("PRAGMA table_info(permission_requests)").fetchall()}
        if "pid" not in request_columns:
            add(conn, "permission_requests", "pid", "INTEGER")

    def _connect(self) -> sqlite3.Connection:
        # timeout: wait for another process's write lock instead of raising
        # "database is locked" immediately — needed once the daemon and a
        # TUI instance can both be writing to the same file concurrently.
        # 30 s: on a slow disk under heavy I/O a single commit can take longer
        # than the former 10 s, and the lock error then crashed callers.
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        # WAL: readers (the TUI redrawing) no longer block on a writer and
        # vice versa. The mode is stored in the file, so this is a no-op once
        # set; if another process holds the lock right now, keep the old mode.
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            pass
        # WAL + NORMAL: a commit no longer waits for an fsync of the log (the
        # slow part on a spinning disk). A power cut can lose the last few
        # commits, but never corrupts the database.
        try:
            conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.OperationalError:
            pass
        return conn

    def create_queue(
        self,
        name: str,
        project_path: str,
        session_id: str,
        always_resume: bool = False,
        delivery_mode: DeliveryMode = DeliveryMode.HEADLESS,
        launch_flags: list[str] | None = None,
        first_run_flags: list[str] | None = None,
        auto_continue: bool = True,
        routine_id: int | None = None,
        profile: str = "",
    ) -> Queue:
        if delivery_mode == DeliveryMode.LIVE_TERMINAL and launch_flags is None:
            # No flags at all (NULL) reads as a legacy conversation that runs with every permission skipped
            # (gitops.claude_can_run_commands). A live session's permission mode is not known to ccc: it is
            # never that, whoever creates it and however (see _migrate_live_session_flags for older rows).
            launch_flags = []
        now = datetime.now().isoformat()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO queues (name, project_path, session_id, status, created_at, updated_at, "
                "always_resume, delivery_mode, launch_flags, first_run_flags, auto_continue, routine_id, profile) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    name,
                    project_path,
                    session_id,
                    QueueStatus.IDLE.value,
                    now,
                    now,
                    int(always_resume),
                    delivery_mode.value,
                    _dump_flags(launch_flags),
                    _dump_flags(first_run_flags),
                    int(auto_continue),
                    routine_id,
                    profile,
                ),
            )
            conn.commit()
            queue_id = cur.lastrowid
        queue = self.get_queue(queue_id)
        from ccc import ccc_events

        # The conversation that started it (parent_id, set right after by `ccc conversation new`) is looked up
        # when the daemon reads the event (pipeline_events.check_ccc).
        ccc_events.emit(self, "conversation.created", {**ccc_events.conversation_data(queue),
                                                        "mode": delivery_mode.value, "account": profile})
        return queue

    def get_queue_by_path(self, project_path: str) -> Queue | None:
        """The single queue for a bare directory (the plain `ccc
        add <path>` flow). Multiple queues CAN share a project_path now
        (one per attached live session — see get_queue_by_session_id), so
        this returns the oldest one for that path; use
        get_queue_by_session_id for anything discovery-related."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM queues WHERE project_path = ? ORDER BY id LIMIT 1", (project_path,)
            ).fetchone()
            return self._row_to_queue(row) if row else None

    def get_queue_by_session_id(self, session_id: str) -> Queue | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM queues WHERE session_id = ?", (session_id,)).fetchone()
            return self._row_to_queue(row) if row else None

    def get_queue(self, queue_id: int) -> Queue:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM queues WHERE id = ?", (queue_id,)).fetchone()
            return self._row_to_queue(row)

    def rename_queue(self, queue_id: int, name: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE queues SET name = ?, updated_at = ? WHERE id = ?",
                         (name, datetime.now().isoformat(), queue_id))

    def list_queues(self) -> list[Queue]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM queues ORDER BY name").fetchall()
            return [self._row_to_queue(r) for r in rows]

    def set_queue_session(self, queue_id: int, session_id: str) -> None:
        """Adopt the session id Claude Code actually used (fork / from-PR
        first runs return a new one). Clears the one-shot first-run flags;
        later runs plain --resume it. Raises sqlite3.IntegrityError if the
        id already belongs to another queue."""
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE queues SET session_id = ?, first_run_flags = NULL, always_resume = 1, updated_at = ? "
                "WHERE id = ?",
                (session_id, datetime.now().isoformat(), queue_id),
            )
            conn.commit()

    def recent_project_paths(self, limit: int = 10) -> list[str]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT project_path, MAX(updated_at) AS last FROM queues "
                "GROUP BY project_path ORDER BY last DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [r["project_path"] for r in rows]

    def update_queue_status(
        self,
        queue_id: int,
        status: QueueStatus,
        next_retry_at: datetime | None = None,
        last_error: str | None = None,
    ) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE queues SET status = ?, next_retry_at = ?, last_error = ?, updated_at = ? WHERE id = ?",
                (
                    status.value,
                    next_retry_at.isoformat() if next_retry_at else None,
                    last_error,
                    datetime.now().isoformat(),
                    queue_id,
                ),
            )
            conn.commit()

    def retry_queue(self, queue_id: int) -> bool:
        """r in the TUI: get a queue that stopped going again. Blocked on an
        error: the task that failed goes back to pending — it keeps its
        place, so it runs first — and is tried again. Paused at a usage
        limit: it just carries on. Waiting for a reset by itself: it stops
        waiting now (before it sends anything the daemon asks the account's
        limits again, so a limit that really is used up holds it again).
        False if the queue was none of them."""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT status FROM queues WHERE id = ?", (queue_id,)).fetchone()
            if row is None or row["status"] not in (QueueStatus.BLOCKED_ERROR.value, QueueStatus.PAUSED_LIMIT.value,
                                                    QueueStatus.WAITING_RETRY.value):
                return False
            if row["status"] == QueueStatus.BLOCKED_ERROR.value:
                # The run that blocked it is the queue's latest one.
                last = conn.execute(
                    "SELECT queue_item_id, status FROM prompt_runs WHERE queue_id = ? ORDER BY id DESC LIMIT 1",
                    (queue_id,),
                ).fetchone()
                if last is not None and last["status"] == RunStatus.ERROR.value and last["queue_item_id"] is not None:
                    conn.execute(
                        "UPDATE queue_items SET status = ? WHERE id = ? AND status = ?",
                        (ItemStatus.PENDING.value, last["queue_item_id"], ItemStatus.FAILED.value),
                    )
            conn.execute(
                "UPDATE queues SET status = ?, next_retry_at = NULL, last_error = NULL, updated_at = ? WHERE id = ?",
                (QueueStatus.IDLE.value, datetime.now().isoformat(), queue_id),
            )
            conn.commit()
            return True

    def ensure_not_archived(self, queue_id: int) -> None:
        """Raise ArchivedConversationError for an archived conversation: it is
        frozen, so nothing may be added to it until it's restored."""
        queue = self.find_queue(queue_id)
        if queue is not None and queue.archived:
            raise ArchivedConversationError(
                _("'{name}' is archived — restore it from the Archive first.").format(name=queue.name))

    def add_queue_item(self, queue_id: int, prompt_text: str, not_before: datetime | None = None,
                       routine_id: int | None = None, model: str | None = None) -> QueueItem:
        with closing(self._connect()) as conn:
            now = datetime.now().isoformat()
            # The position is worked out inside the INSERT itself: read in a statement of its own, two writers
            # (the TUI and the API, a routine) got the same one and the order of their tasks was a toss-up.
            cur = conn.execute(
                "INSERT INTO queue_items (queue_id, prompt_text, position, status, added_at, not_before, routine_id, "
                "model) SELECT ?, ?, COALESCE(MAX(position), -1) + 1, ?, ?, ?, ?, ? FROM queue_items WHERE queue_id = ?",
                (queue_id, prompt_text, ItemStatus.PENDING.value, now,
                 not_before.isoformat() if not_before else None, routine_id, model, queue_id),
            )
            conn.commit()
            item_id = cur.lastrowid
            row = conn.execute("SELECT * FROM queue_items WHERE id = ?", (item_id,)).fetchone()
            return self._row_to_item(row)

    def next_pending_item(self, queue_id: int) -> QueueItem | None:
        """Read-only peek at the next pending item (for display). Does not
        claim it — two callers can see the same item. Use
        claim_next_pending_item() to actually take ownership of one."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM queue_items WHERE queue_id = ? AND status = ? ORDER BY position, id LIMIT 1",
                (queue_id, ItemStatus.PENDING.value),
            ).fetchone()
            return self._row_to_item(row) if row else None

    def claim_next_pending_item(self, queue_id: int) -> QueueItem | None:
        """Atomically transition the oldest pending item to 'running' and
        return it. Safe to call from multiple processes against the same
        SQLite file at once — SQLite's write lock makes the UPDATE...WHERE
        a single atomic claim, so at most one caller ever gets a given item
        (everyone else's UPDATE matches zero rows and gets None back)."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "UPDATE queue_items SET status = ? "
                "WHERE id = ("
                "  SELECT id FROM queue_items WHERE queue_id = ? AND status = ? "
                "  ORDER BY position, id LIMIT 1"
                ") AND status = ? "
                "RETURNING *",
                (
                    ItemStatus.RUNNING.value,
                    queue_id,
                    ItemStatus.PENDING.value,
                    ItemStatus.PENDING.value,
                ),
            ).fetchone()
            conn.commit()
            return self._row_to_item(row) if row else None

    def count_pending_items(self, queue_id: int) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM queue_items WHERE queue_id = ? AND status = ?",
                (queue_id, ItemStatus.PENDING.value),
            ).fetchone()
            return row[0]

    def count_all_pending_items(self) -> int:
        """Pending items of all conversations that aren't archived (the menu's Tasks count)."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM queue_items i JOIN queues q ON q.id = i.queue_id "
                "WHERE i.status = ? AND NOT q.archived",
                (ItemStatus.PENDING.value,),
            ).fetchone()
            return row[0]

    def list_undelivered_items(self, queue_id: int) -> list[QueueItem]:
        """Pending items plus the one being delivered now (it waits for Claude Code to be free): all of them
        are a message the person wrote and Claude hasn't got yet."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM queue_items WHERE queue_id = ? AND status IN (?, ?) ORDER BY position, id",
                (queue_id, ItemStatus.PENDING.value, ItemStatus.RUNNING.value),
            ).fetchall()
            return [self._row_to_item(r) for r in rows]

    def list_open_items(self) -> list[QueueItem]:
        """Every task that hasn't finished — pending, or the one being delivered now — of the conversations
        that aren't archived, by conversation then queue position (the Tasks & Routines page). Done
        ones aren't kept for it: a finished task is history, the page shows what is still to do."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT i.* FROM queue_items i JOIN queues q ON q.id = i.queue_id "
                "WHERE i.status IN (?, ?) AND NOT q.archived ORDER BY q.id, i.position, i.id",
                (ItemStatus.PENDING.value, ItemStatus.RUNNING.value),
            ).fetchall()
            return [self._row_to_item(r) for r in rows]

    def list_pending_items(self, queue_id: int) -> list[QueueItem]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM queue_items WHERE queue_id = ? AND status = ? ORDER BY position, id",
                (queue_id, ItemStatus.PENDING.value),
            ).fetchall()
            return [self._row_to_item(r) for r in rows]

    def _set_queue_flag(self, queue_id: int, column: str, value: bool) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                f"UPDATE queues SET {column} = ?, updated_at = ? WHERE id = ?",
                (int(value), datetime.now().isoformat(), queue_id),
            )
            conn.commit()

    def set_queue_auto_continue(self, queue_id: int, value: bool) -> None:
        """Switch auto-continue; a conversation already waiting at a usage
        limit changes its wait accordingly (#243): turning it on makes a
        stopped one carry on at the reset, turning it off makes a waiting one
        stop and wait for the user."""
        self._set_queue_flag(queue_id, "auto_continue", value)
        queue = self.find_queue(queue_id)
        if queue is None or queue.next_retry_at is None:
            return
        if value and queue.status == QueueStatus.PAUSED_LIMIT:
            self.update_queue_status(queue_id, QueueStatus.WAITING_RETRY, next_retry_at=queue.next_retry_at)
        elif not value and queue.status == QueueStatus.WAITING_RETRY and queue.last_error is None:
            # (a wait for the user's usage reserve keeps its note and stays)
            self.update_queue_status(queue_id, QueueStatus.PAUSED_LIMIT, next_retry_at=queue.next_retry_at)

    def set_queue_paused(self, queue_id: int, value: bool) -> None:
        self._set_queue_flag(queue_id, "paused", value)

    def set_queue_archived(self, queue_id: int, value: bool) -> None:
        before = self.get_queue(queue_id)
        self._set_queue_flag(queue_id, "archived", value)
        if value and before is not None and not before.archived:
            from ccc import ccc_events

            ccc_events.emit(self, "conversation.archived", ccc_events.conversation_data(before))
        if value:  # archived: off its board (#264) — restored, it is back in Conversations
            with closing(self._connect()) as conn:
                conn.execute("DELETE FROM board_tiles WHERE queue_id = ?", (queue_id,))
                self._renumber_tiles(conn)
                conn.commit()

    def request_account_switch(self, queue_id: int, profile: str) -> None:
        """Ask the daemon to move the conversation to account `profile` ("" = the default one, #416)."""
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE queues SET switch_to = ?, updated_at = ? WHERE id = ?",
                         (profile, datetime.now().isoformat(), queue_id))

    def clear_account_switch(self, queue_id: int) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE queues SET switch_to = NULL WHERE id = ?", (queue_id,))

    def set_queue_profile(self, queue_id: int, profile: str) -> None:
        """The account the conversation runs under from now on (#416)."""
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE queues SET profile = ?, updated_at = ? WHERE id = ?",
                         (profile, datetime.now().isoformat(), queue_id))

    def set_queue_switch_account(self, queue_id: int, value: bool | None) -> None:
        """May ccc move the conversation to another account at a usage limit (#416)? None = as Settings says."""
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE queues SET switch_account = ?, updated_at = ? WHERE id = ?",
                         (None if value is None else int(value), datetime.now().isoformat(), queue_id))

    def set_remote_control_url(self, queue_id: int, url: str | None) -> None:
        with closing(self._connect()) as conn:
            conn.execute("UPDATE queues SET remote_control_url = ? WHERE id = ?", (url, queue_id))
            conn.commit()

    def add_queue_item_front(self, queue_id: int, prompt_text: str) -> QueueItem:
        """Queue a prompt ahead of everything pending (e.g. "continue" after
        a usage limit interrupted the current task)."""
        with closing(self._connect()) as conn:
            # One statement, as in add_queue_item: no two writers get the same position.
            cur = conn.execute(
                "INSERT INTO queue_items (queue_id, prompt_text, position, status, added_at) "
                "SELECT ?, ?, COALESCE(MIN(position), 0) - 1, ?, ? FROM queue_items WHERE queue_id = ?",
                (queue_id, prompt_text, ItemStatus.PENDING.value, datetime.now().isoformat(), queue_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM queue_items WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self._row_to_item(row)

    def find_queue(self, queue_id: int) -> Queue | None:
        """Like get_queue, but None for a queue that no longer exists."""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM queues WHERE id = ?", (queue_id,)).fetchone()
            return self._row_to_queue(row) if row else None

    def delete_queue(self, queue_id: int) -> None:
        """Remove a conversation: its queue, items and approvals, and the
        texts of its runs. The token numbers stay (runs, per-model and
        remote-control usage) under its old name in deleted_queues, so the
        usage history doesn't change when a conversation is deleted.
        Claude Code's own transcript is left alone."""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT name, project_path FROM queues WHERE id = ?", (queue_id,)).fetchone()
            if row is not None:
                conn.execute(
                    "INSERT OR REPLACE INTO deleted_queues (queue_id, name, project_path, deleted_at) VALUES (?, ?, ?, ?)",
                    (queue_id, row["name"], row["project_path"], datetime.now().isoformat()),
                )
            conn.execute(
                "UPDATE prompt_runs SET prompt_text = '', result_text = NULL, error_text = NULL WHERE queue_id = ?",
                (queue_id,),
            )
            conn.execute("DELETE FROM queue_items WHERE queue_id = ?", (queue_id,))
            conn.execute("DELETE FROM routines WHERE queue_id = ?", (queue_id,))
            conn.execute("DELETE FROM reviews WHERE queue_id = ?", (queue_id,))
            conn.execute("DELETE FROM goals WHERE queue_id = ?", (queue_id,))
            conn.execute("DELETE FROM workflow_events WHERE run_id IN (SELECT id FROM workflow_runs WHERE queue_id = ?)",
                         (queue_id,))
            conn.execute("DELETE FROM workflow_runs WHERE queue_id = ?", (queue_id,))
            conn.execute("DELETE FROM permission_requests WHERE queue_id = ?", (queue_id,))
            conn.execute("DELETE FROM permission_allow WHERE queue_id = ?", (queue_id,))
            conn.execute("DELETE FROM conversation_groups WHERE queue_id = ?", (queue_id,))
            conn.execute("DELETE FROM board_tiles WHERE queue_id = ?", (queue_id,))
            self._renumber_tiles(conn)
            conn.execute("DELETE FROM queues WHERE id = ?", (queue_id,))
            conn.commit()
        if row is not None:
            from ccc import ccc_events, images

            images.delete_for(queue_id)  # the images sent in it (ccc_android#113) go with it
            ccc_events.emit(self, "conversation.deleted", {"conversation_id": queue_id, "conversation": row["name"],
                                                           "folder": row["project_path"]})

    # --- groups in the list (ccc.groups) -----------------------------------------

    def conversation_groups(self) -> dict[int, str]:
        with closing(self._connect()) as conn:
            return {row["queue_id"]: row["name"]
                    for row in conn.execute("SELECT queue_id, name FROM conversation_groups").fetchall()}

    def set_conversation_group(self, queue_id: int, name: str | None) -> None:
        """Put a conversation into a group; None / "" takes it out."""
        with closing(self._connect()) as conn:
            if name:
                conn.execute(
                    "INSERT INTO conversation_groups (queue_id, name) VALUES (?, ?) "
                    "ON CONFLICT(queue_id) DO UPDATE SET name = excluded.name",
                    (queue_id, name),
                )
            else:
                conn.execute("DELETE FROM conversation_groups WHERE queue_id = ?", (queue_id,))
            conn.commit()

    def rename_conversation_group(self, old: str, new: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute("UPDATE conversation_groups SET name = ? WHERE name = ?", (new, old))
            conn.commit()

    def delete_conversation_group(self, name: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM conversation_groups WHERE name = ?", (name,))
            conn.commit()

    # --- boards (#264, ccc.boards) ---------------------------------------------

    @staticmethod
    def _row_to_board(row: sqlite3.Row) -> Board:
        return Board(id=row["id"], name=row["name"], preset=row["preset"], shape=row["shape"],
                     is_open=bool(row["is_open"]), position=row["position"])

    @staticmethod
    def _row_to_tile(row: sqlite3.Row) -> BoardTile:
        resume = None
        if row["queue_id"] is None and row["resume"]:
            try:
                resume = json.loads(row["resume"])
            except ValueError:
                resume = None  # written by something else: nothing to offer
        return BoardTile(id=row["id"], board_id=row["board_id"], position=row["position"],
                         queue_id=row["queue_id"], folder=row["folder"],
                         resume=resume if isinstance(resume, dict) else None)

    def list_boards(self) -> list[Board]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM boards ORDER BY position, id").fetchall()
            return [self._row_to_board(r) for r in rows]

    def find_board(self, board_id: int) -> Board | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM boards WHERE id = ?", (board_id,)).fetchone()
            return self._row_to_board(row) if row else None

    def create_board(self, name: str, preset: int) -> Board:
        with closing(self._connect()) as conn:
            position = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM boards").fetchone()[0]
            cur = conn.execute(
                "INSERT INTO boards (name, preset, position, created_at) VALUES (?, ?, ?, ?)",
                (name, preset, position, datetime.now().isoformat()),
            )
            conn.commit()
            return self._row_to_board(conn.execute("SELECT * FROM boards WHERE id = ?", (cur.lastrowid,)).fetchone())

    _BOARD_FIELDS = ("name", "preset", "shape", "is_open")

    def update_board(self, board_id: int, **fields) -> None:
        """Change name / preset / shape (None = the preset's) / is_open."""
        unknown = set(fields) - set(self._BOARD_FIELDS)
        if unknown:
            raise ValueError(f"unknown board fields: {sorted(unknown)}")
        if not fields:
            return
        values = [int(v) if isinstance(v, bool) else v for v in fields.values()]
        with closing(self._connect()) as conn:
            conn.execute(f"UPDATE boards SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                         (*values, board_id))
            conn.commit()

    def delete_board(self, board_id: int) -> list[BoardTile]:
        """Delete a board; its conversations are back in Conversations (nothing
        else is deleted). Returns the tiles it had (to end their shells)."""
        tiles = self.board_tiles(board_id)
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM board_tiles WHERE board_id = ?", (board_id,))
            conn.execute("DELETE FROM boards WHERE id = ?", (board_id,))
            conn.commit()
        return tiles

    @staticmethod
    def _renumber_tiles(conn: sqlite3.Connection) -> None:
        """Every board's tiles numbered 1…n again (one was taken off)."""
        conn.execute(
            "UPDATE board_tiles SET position = (SELECT COUNT(*) FROM board_tiles AS t WHERE t.board_id = "
            "board_tiles.board_id AND (t.position < board_tiles.position OR "
            "(t.position = board_tiles.position AND t.id <= board_tiles.id)))"
        )

    def board_tiles(self, board_id: int) -> list[BoardTile]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM board_tiles WHERE board_id = ? ORDER BY position, id",
                                (board_id,)).fetchall()
            return [self._row_to_tile(r) for r in rows]

    def find_board_tile(self, tile_id: int) -> BoardTile | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM board_tiles WHERE id = ?", (tile_id,)).fetchone()
            return self._row_to_tile(row) if row else None

    def set_board_tiles(self, board_id: int, tiles: list[tuple[int | None, int | None, str | None]]) -> list[BoardTile]:
        """The board's tiles, in order: (tile id to keep or None for a new one,
        conversation id, shell folder) — a conversation XOR a folder. Tiles
        not listed are removed; a conversation on another board moves here."""
        with closing(self._connect()) as conn:
            keep = [tile_id for tile_id, _queue, _folder in tiles if tile_id is not None]
            marks = ",".join("?" * len(keep))
            conn.execute(f"DELETE FROM board_tiles WHERE board_id = ?{f' AND id NOT IN ({marks})' if keep else ''}",
                         (board_id, *keep))
            for position, (tile_id, queue_id, folder) in enumerate(tiles, start=1):
                if queue_id is not None:
                    conn.execute("DELETE FROM board_tiles WHERE queue_id = ? AND id IS NOT ?", (queue_id, tile_id))
                if tile_id is None:
                    conn.execute("INSERT INTO board_tiles (board_id, position, queue_id, folder) VALUES (?, ?, ?, ?)",
                                 (board_id, position, queue_id, None if queue_id is not None else folder))
                else:
                    conn.execute("UPDATE board_tiles SET position = ?, queue_id = ?, folder = ? WHERE id = ?",
                                 (position, queue_id, None if queue_id is not None else folder, tile_id))
            conn.commit()
        return self.board_tiles(board_id)

    def order_board_tiles(self, board_id: int, tile_ids: list[int]) -> None:
        """The tiles' numbers as on screen now (moved in layout mode)."""
        with closing(self._connect()) as conn:
            for position, tile_id in enumerate(tile_ids, start=1):
                conn.execute("UPDATE board_tiles SET position = ? WHERE id = ? AND board_id = ?",
                             (position, tile_id, board_id))
            conn.commit()

    def remove_board_tile(self, tile_id: int) -> BoardTile | None:
        """Take a tile off its board (its conversation is back in Conversations)."""
        tile = self.find_board_tile(tile_id)
        if tile is None:
            return None
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM board_tiles WHERE id = ?", (tile_id,))
            self._renumber_tiles(conn)
            conn.commit()
        return tile

    def shell_tiles(self) -> list[BoardTile]:
        """Every board's shell tiles."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM board_tiles WHERE queue_id IS NULL ORDER BY id").fetchall()
            return [self._row_to_tile(r) for r in rows]

    def set_queue_parent(self, queue_id: int, parent_id: int | None, depth: int) -> None:
        """An agent started the conversation (#411): from `parent_id` (None: not from a ccc conversation),
        `depth` agents deep."""
        with closing(self._connect()) as conn:
            conn.execute("UPDATE queues SET parent_id = ?, agent_depth = ? WHERE id = ?", (parent_id, depth, queue_id))
            conn.commit()

    def add_agent_call(self, caller_queue_id: int | None, caller: str, action: str, queue_id: int | None = None,
                       tile_id: int | None = None, detail: str = "") -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO agent_calls (at, caller_queue_id, caller, action, queue_id, tile_id, detail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (datetime.now().isoformat(), caller_queue_id, caller, action, queue_id, tile_id, detail[:500]))
            conn.commit()

    def agent_calls(self, queue_id: int, limit: int = 20) -> list[dict]:
        """The calls an agent made of this conversation or from it, newest first."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM agent_calls WHERE queue_id = ? OR caller_queue_id = ? ORDER BY id DESC LIMIT ?",
                (queue_id, queue_id, limit)).fetchall()
            return [dict(r) for r in rows]

    def count_agent_calls(self, action: str, since: datetime) -> int:
        with closing(self._connect()) as conn:
            return conn.execute("SELECT COUNT(*) FROM agent_calls WHERE action = ? AND at >= ?",
                                (action, since.isoformat())).fetchone()[0]

    def add_delivered_item(self, queue_id: int, prompt_text: str) -> QueueItem:
        """A message typed straight into the conversation's live Claude Code (`ccc conversation send --now`):
        recorded as a task that is done already, so the daemon never takes it up."""
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO queue_items (queue_id, prompt_text, position, status, added_at) "
                "SELECT ?, ?, COALESCE(MAX(position), -1) + 1, ?, ? FROM queue_items WHERE queue_id = ?",
                (queue_id, prompt_text, ItemStatus.DONE.value, datetime.now().isoformat(), queue_id))
            conn.commit()
            return self._row_to_item(conn.execute("SELECT * FROM queue_items WHERE id = ?", (cur.lastrowid,)).fetchone())

    def count_ready_items(self, queue_id: int) -> int:
        """Pending tasks that may start now (not scheduled for later)."""
        with closing(self._connect()) as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM queue_items WHERE queue_id = ? AND status = ? AND "
                "(not_before IS NULL OR not_before <= ?)",
                (queue_id, ItemStatus.PENDING.value, datetime.now().isoformat())).fetchone()[0]

    def set_tile_resume(self, tile_id: int, resume: dict | None) -> None:
        """What ran in the shell tile (ccc.tile_resume); None: nothing to offer."""
        with closing(self._connect()) as conn:
            conn.execute("UPDATE board_tiles SET resume = ? WHERE id = ? AND queue_id IS NULL",
                         (json.dumps(resume) if resume is not None else None, tile_id))
            conn.commit()

    def boarded_queues(self) -> dict[int, int]:
        """{conversation id: board id} of every conversation on a board."""
        with closing(self._connect()) as conn:
            return {row["queue_id"]: row["board_id"] for row in
                    conn.execute("SELECT queue_id, board_id FROM board_tiles WHERE queue_id IS NOT NULL").fetchall()}

    # --- routines (ccc.routines) -----------------------------------------------

    def add_routine(self, queue_id: int, name: str, prompt_text: str, schedule_kind: str, schedule_value: str,
                    cron: str, target: RoutineTarget, next_run_at: datetime | None) -> Routine:
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO routines (queue_id, name, prompt_text, schedule_kind, schedule_value, cron, target, "
                "next_run_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (queue_id, name, prompt_text, schedule_kind, schedule_value, cron, target.value,
                 next_run_at.isoformat() if next_run_at else None, datetime.now().isoformat()),
            )
            conn.commit()
            routine_id = cur.lastrowid
        return self.get_routine(routine_id)

    def find_routine(self, routine_id: int) -> Routine | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM routines WHERE id = ?", (routine_id,)).fetchone()
            return self._row_to_routine(row) if row else None

    def get_routine(self, routine_id: int) -> Routine:
        routine = self.find_routine(routine_id)
        if routine is None:
            raise KeyError(routine_id)
        return routine

    def list_routines(self) -> list[Routine]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM routines ORDER BY id").fetchall()
            return [self._row_to_routine(r) for r in rows]

    def _update_row(self, table: str, row_id: int, fields: dict) -> None:
        """UPDATE one row's columns from keyword fields — what update_routine / _review / _goal / _workflow_run
        share. Datetimes and enums are stored as text, booleans as 0/1."""
        if not fields:
            return
        values = []
        for value in fields.values():
            if isinstance(value, datetime):
                value = value.isoformat()
            elif isinstance(value, Enum):
                value = value.value
            elif isinstance(value, bool):
                value = int(value)
            values.append(value)
        columns = ", ".join(f"{name} = ?" for name in fields)
        with closing(self._connect()) as conn:
            conn.execute(f"UPDATE {table} SET {columns} WHERE id = ?", (*values, row_id))
            conn.commit()

    def update_routine(self, routine_id: int, **fields) -> None:
        """Set columns of a routine (datetimes and enums are stored as text)."""
        self._update_row("routines", routine_id, fields)

    def delete_routine(self, routine_id: int) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM routines WHERE id = ?", (routine_id,))
            conn.commit()

    def routine_items_active(self, routine_id: int) -> int:
        """Tasks a routine queued that haven't finished (pending or running)."""
        with closing(self._connect()) as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM queue_items WHERE routine_id = ? AND status IN (?, ?)",
                (routine_id, ItemStatus.PENDING.value, ItemStatus.RUNNING.value),
            ).fetchone()[0]

    def routine_queues(self, routine_id: int | None = None, archived: bool | None = None) -> list[Queue]:
        """Conversations routines started (one routine's, or every one)."""
        sql, args = "SELECT * FROM queues WHERE routine_id IS NOT NULL", []
        if routine_id is not None:
            sql, args = sql + " AND routine_id = ?", [*args, routine_id]
        if archived is not None:
            sql, args = sql + " AND archived = ?", [*args, int(archived)]
        with closing(self._connect()) as conn:
            return [self._row_to_queue(r) for r in conn.execute(sql + " ORDER BY id", args).fetchall()]

    @staticmethod
    def _row_to_routine(row: sqlite3.Row) -> Routine:
        def when(column: str) -> datetime | None:
            return datetime.fromisoformat(row[column]) if row[column] else None

        return Routine(
            id=row["id"], queue_id=row["queue_id"], name=row["name"], prompt_text=row["prompt_text"],
            schedule_kind=row["schedule_kind"], schedule_value=row["schedule_value"], cron=row["cron"],
            target=RoutineTarget(row["target"]), enabled=bool(row["enabled"]), next_run_at=when("next_run_at"),
            last_run_at=when("last_run_at"), last_status=row["last_status"], skipped=row["skipped"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    # --- reviews (ccc.reviews) -------------------------------------------------

    def add_review(self, queue_id: int, instructions: str = "", until_pass: bool = False, round: int = 1,
                   max_rounds: int = 1, loop_id: int | None = None, goal_id: int | None = None,
                   model: str | None = None, base_run_id: int = 0) -> Review:
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO reviews (queue_id, instructions, until_pass, round, max_rounds, loop_id, goal_id, model, "
                "base_run_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (queue_id, instructions, int(until_pass), round, max_rounds, loop_id, goal_id, model, base_run_id,
                 datetime.now().isoformat()),
            )
            conn.commit()
            review_id = cur.lastrowid
        return self.get_review(review_id)

    def find_review(self, review_id: int) -> Review | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
            return self._row_to_review(row) if row else None

    def get_review(self, review_id: int) -> Review:
        review = self.find_review(review_id)
        if review is None:
            raise KeyError(review_id)
        return review

    def list_reviews(self, queue_id: int | None = None, status: ReviewStatus | None = None) -> list[Review]:
        """Newest first."""
        sql, args = "SELECT * FROM reviews WHERE 1 = 1", []
        if queue_id is not None:
            sql, args = sql + " AND queue_id = ?", [*args, queue_id]
        if status is not None:
            sql, args = sql + " AND status = ?", [*args, status.value]
        with closing(self._connect()) as conn:
            return [self._row_to_review(r) for r in conn.execute(sql + " ORDER BY id DESC", args).fetchall()]

    def update_review(self, review_id: int, **fields) -> None:
        self._update_row("reviews", review_id, fields)

    def task_runs_after(self, queue_id: int, run_id: int) -> list[PromptRun]:
        """The conversation's task runs (not reviews) newer than run_id, oldest first."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM prompt_runs WHERE queue_id = ? AND id > ? AND review_id IS NULL "
                "AND workflow_run_id IS NULL ORDER BY id",
                (queue_id, run_id),
            ).fetchall()
            return [self._row_to_run(r) for r in rows]

    def last_task_run_id(self) -> int:
        """The newest task run of any conversation (not reviews, not hooks)."""
        with closing(self._connect()) as conn:
            return conn.execute("SELECT COALESCE(MAX(id), 0) FROM prompt_runs WHERE review_id IS NULL "
                                "AND workflow_run_id IS NULL").fetchone()[0]

    def task_runs_after_all(self, run_id: int) -> list[PromptRun]:
        """Task runs of every conversation newer than run_id, oldest first."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM prompt_runs WHERE id > ? AND review_id IS NULL "
                                "AND workflow_run_id IS NULL ORDER BY id", (run_id,)).fetchall()
            return [self._row_to_run(r) for r in rows]

    def runs_of_item(self, item_id: int) -> list[PromptRun]:
        """The runs of one task, oldest first."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM prompt_runs WHERE queue_item_id = ? ORDER BY id", (item_id,)).fetchall()
            return [self._row_to_run(r) for r in rows]

    def last_run_id(self, queue_id: int) -> int:
        with closing(self._connect()) as conn:
            return conn.execute(
                "SELECT COALESCE(MAX(id), 0) FROM prompt_runs WHERE queue_id = ? AND review_id IS NULL "
                "AND workflow_run_id IS NULL", (queue_id,)
            ).fetchone()[0]

    def get_item(self, item_id: int) -> QueueItem | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM queue_items WHERE id = ?", (item_id,)).fetchone()
            return self._row_to_item(row) if row else None

    @staticmethod
    def _row_to_review(row: sqlite3.Row) -> Review:
        def when(column: str) -> datetime | None:
            return datetime.fromisoformat(row[column]) if row[column] else None

        return Review(
            id=row["id"], queue_id=row["queue_id"], status=ReviewStatus(row["status"]),
            instructions=row["instructions"], until_pass=bool(row["until_pass"]), round=row["round"],
            max_rounds=row["max_rounds"], loop_id=row["loop_id"], scope=row["scope"],
            base_run_id=row["base_run_id"], last_run_id=row["last_run_id"], verdict=Verdict(row["verdict"]) if row["verdict"] else None,
            report=row["report"], error=row["error"], fix_item_id=row["fix_item_id"],
            not_before=when("not_before"), created_at=datetime.fromisoformat(row["created_at"]),
            finished_at=when("finished_at"), goal_id=row["goal_id"], model=row["model"],
        )

    # --- goals (ccc.goals) -------------------------------------------------------

    def add_goal(self, queue_id: int, goal: str, check_command: str, max_rounds: int, base_run_id: int) -> Goal:
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO goals (queue_id, goal, check_command, max_rounds, base_run_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (queue_id, goal, check_command, max_rounds, base_run_id, datetime.now().isoformat()),
            )
            conn.commit()
            goal_id = cur.lastrowid
        return self.get_goal(goal_id)

    def find_goal(self, goal_id: int) -> Goal | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone()
            return self._row_to_goal(row) if row else None

    def get_goal(self, goal_id: int) -> Goal:
        goal = self.find_goal(goal_id)
        if goal is None:
            raise KeyError(goal_id)
        return goal

    def list_goals(self, queue_id: int | None = None, status: GoalStatus | None = None) -> list[Goal]:
        """Newest first."""
        sql, args = "SELECT * FROM goals WHERE 1 = 1", []
        if queue_id is not None:
            sql, args = sql + " AND queue_id = ?", [*args, queue_id]
        if status is not None:
            sql, args = sql + " AND status = ?", [*args, status.value]
        with closing(self._connect()) as conn:
            return [self._row_to_goal(r) for r in conn.execute(sql + " ORDER BY id DESC", args).fetchall()]

    def latest_goals(self) -> dict[int, Goal]:
        """The newest goal of every conversation that has one, in one query (the Dashboard and the API list)."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM goals WHERE id IN (SELECT MAX(id) FROM goals GROUP BY queue_id)").fetchall()
        return {r["queue_id"]: self._row_to_goal(r) for r in rows}

    def update_goal(self, goal_id: int, **fields) -> None:
        self._update_row("goals", goal_id, fields)

    @staticmethod
    def _row_to_goal(row: sqlite3.Row) -> Goal:
        return Goal(
            id=row["id"], queue_id=row["queue_id"], goal=row["goal"], check_command=row["check_command"],
            max_rounds=row["max_rounds"], round=row["round"], status=GoalStatus(row["status"]),
            phase=GoalPhase(row["phase"]), item_id=row["item_id"], review_id=row["review_id"],
            base_run_id=row["base_run_id"], last_reason=row["last_reason"],
            created_at=datetime.fromisoformat(row["created_at"]),
            finished_at=datetime.fromisoformat(row["finished_at"]) if row["finished_at"] else None,
        )

    # --- workflows (ccc.workflows) -----------------------------------------------

    def save_workflow_template(self, name: str, definition: dict) -> None:
        with closing(self._connect()) as conn:
            conn.execute("INSERT INTO workflow_templates (name, definition) VALUES (?, ?) "
                         "ON CONFLICT(name) DO UPDATE SET definition = excluded.definition",
                         (name, json.dumps(definition, ensure_ascii=False)))
            conn.commit()

    def workflow_templates(self) -> dict[str, dict]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT name, definition FROM workflow_templates ORDER BY name").fetchall()
            return {r["name"]: json.loads(r["definition"]) for r in rows}

    def delete_workflow_template(self, name: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM workflow_templates WHERE name = ?", (name,))
            conn.commit()

    def add_workflow_run(self, queue_id: int, name: str, template: dict, task: str, check_command: str,
                         max_rounds: int, base_run_id: int) -> WorkflowRun:
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO workflow_runs (queue_id, name, template, task, check_command, max_rounds, base_run_id, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (queue_id, name, json.dumps(template, ensure_ascii=False), task, check_command, max_rounds,
                 base_run_id, datetime.now().isoformat()),
            )
            conn.commit()
            run_id = cur.lastrowid
        return self.get_workflow_run(run_id)

    def find_workflow_run(self, run_id: int) -> WorkflowRun | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
            return self._row_to_workflow_run(row) if row else None

    def get_workflow_run(self, run_id: int) -> WorkflowRun:
        run = self.find_workflow_run(run_id)
        if run is None:
            raise KeyError(run_id)
        return run

    def list_workflow_runs(self, queue_id: int | None = None) -> list[WorkflowRun]:
        """Newest first."""
        sql, args = "SELECT * FROM workflow_runs", []
        if queue_id is not None:
            sql, args = sql + " WHERE queue_id = ?", [queue_id]
        with closing(self._connect()) as conn:
            return [self._row_to_workflow_run(r) for r in conn.execute(sql + " ORDER BY id DESC", args).fetchall()]

    def update_workflow_run(self, run_id: int, **fields) -> None:
        self._update_row("workflow_runs", run_id, fields)

    def add_workflow_event(self, run_id: int, step: int, round: int, kind: str, name: str, status: str = "running",
                           verdict: str = "", output: str = "") -> int:
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO workflow_events (run_id, step, round, kind, name, status, verdict, output, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, step, round, kind, name, status, verdict, output, datetime.now().isoformat()),
            )
            conn.commit()
            return cur.lastrowid

    def update_workflow_event(self, event_id: int, status: str, verdict: str = "", output: str = "") -> None:
        with closing(self._connect()) as conn:
            conn.execute("UPDATE workflow_events SET status = ?, verdict = ?, output = ? WHERE id = ?",
                         (status, verdict, output, event_id))
            conn.commit()

    def workflow_events(self, run_id: int) -> list[WorkflowEvent]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM workflow_events WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
            return [WorkflowEvent(id=r["id"], run_id=r["run_id"], step=r["step"], round=r["round"], kind=r["kind"],
                                  name=r["name"], status=r["status"], verdict=r["verdict"], output=r["output"],
                                  created_at=datetime.fromisoformat(r["created_at"])) for r in rows]

    @staticmethod
    def _row_to_workflow_run(row: sqlite3.Row) -> WorkflowRun:
        return WorkflowRun(
            id=row["id"], queue_id=row["queue_id"], name=row["name"], template=json.loads(row["template"]),
            task=row["task"], check_command=row["check_command"], max_rounds=row["max_rounds"],
            status=WorkflowStatus(row["status"]), step=row["step"], round=row["round"],
            base_run_id=row["base_run_id"], item_id=row["item_id"], plan=row["plan"], findings=row["findings"],
            last_reason=row["last_reason"], created_at=datetime.fromisoformat(row["created_at"]),
            finished_at=datetime.fromisoformat(row["finished_at"]) if row["finished_at"] else None,
        )

    # --- workflows (ccc.pipelines, #222) ------------------------------------

    def save_pipeline(self, name: str, definition: dict, next_run_at: datetime | None) -> None:
        """Add a workflow or replace its definition (keeping whether it's on)."""
        now = datetime.now().isoformat()
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO pipelines (name, definition, next_run_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET definition = excluded.definition, "
                "next_run_at = excluded.next_run_at, updated_at = excluded.updated_at",
                (name, json.dumps(definition, ensure_ascii=False), next_run_at.isoformat() if next_run_at else None,
                 now, now),
            )
            conn.commit()

    def list_pipelines(self) -> list[Pipeline]:
        with closing(self._connect()) as conn:
            return [self._row_to_pipeline(r) for r in conn.execute("SELECT * FROM pipelines ORDER BY name")]

    def find_pipeline(self, name: str) -> Pipeline | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM pipelines WHERE name = ?", (name,)).fetchone()
            return self._row_to_pipeline(row) if row else None

    def update_pipeline(self, name: str, **fields) -> None:
        if not fields:
            return
        values = [v.isoformat() if isinstance(v, datetime) else int(v) if isinstance(v, bool) else v
                  for v in fields.values()]
        columns = ", ".join(f"{column} = ?" for column in fields)
        with closing(self._connect()) as conn:
            conn.execute(f"UPDATE pipelines SET {columns} WHERE name = ?", (*values, name))
            conn.commit()

    def delete_pipeline(self, name: str) -> bool:
        """The workflow goes; its runs stay in the history."""
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM pipelines WHERE name = ?", (name,))
            conn.execute("DELETE FROM pipeline_origins WHERE pipeline = ?", (name,))
            conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _row_to_pipeline(row: sqlite3.Row) -> Pipeline:
        return Pipeline(
            name=row["name"], definition=json.loads(row["definition"]), enabled=bool(row["enabled"]),
            next_run_at=datetime.fromisoformat(row["next_run_at"]) if row["next_run_at"] else None,
            created_at=datetime.fromisoformat(row["created_at"]), updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def add_pipeline_run(self, pipeline: str, definition: dict, trigger: str, input: dict,
                         status: PipelineStatus = PipelineStatus.QUEUED, resume: dict | None = None,
                         event: dict | None = None) -> PipelineRun:
        now = datetime.now().isoformat()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO pipeline_runs (pipeline, definition, trigger, input, status, resume, event, created_at, "
                "started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (pipeline, json.dumps(definition, ensure_ascii=False), trigger, json.dumps(input, ensure_ascii=False),
                 status.value, json.dumps(resume or {}, ensure_ascii=False), json.dumps(event or {}, ensure_ascii=False),
                 now,
                 None if status == PipelineStatus.QUEUED else now),
            )
            conn.commit()
            run_id = cur.lastrowid
        return self.find_pipeline_run(run_id)

    def find_pipeline_run(self, run_id: int) -> PipelineRun | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
            return self._row_to_pipeline_run(row) if row else None

    def list_pipeline_runs(self, pipeline: str | None = None, statuses: tuple[PipelineStatus, ...] = (),
                           limit: int | None = None) -> list[PipelineRun]:
        """Newest first."""
        sql, args, where = "SELECT * FROM pipeline_runs", [], []
        if pipeline is not None:
            where.append("pipeline = ?")
            args.append(pipeline)
        if statuses:
            where.append(f"status IN ({', '.join('?' * len(statuses))})")
            args.extend(s.value for s in statuses)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            args.append(limit)
        with closing(self._connect()) as conn:
            return [self._row_to_pipeline_run(r) for r in conn.execute(sql, args).fetchall()]

    def update_pipeline_run(self, run_id: int, **fields) -> None:
        self._update_row("pipeline_runs", run_id, {k: json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v
                                                   for k, v in fields.items()})

    @staticmethod
    def _row_to_pipeline_run(row: sqlite3.Row) -> PipelineRun:
        return PipelineRun(
            id=row["id"], pipeline=row["pipeline"], definition=json.loads(row["definition"]), trigger=row["trigger"],
            input=json.loads(row["input"]), status=PipelineStatus(row["status"]), error=row["error"],
            resume=json.loads(row["resume"]) if "resume" in row.keys() else {},
            event=json.loads(row["event"]) if "event" in row.keys() else {},
            created_at=datetime.fromisoformat(row["created_at"]),
            started_at=datetime.fromisoformat(row["started_at"]) if row["started_at"] else None,
            finished_at=datetime.fromisoformat(row["finished_at"]) if row["finished_at"] else None,
        )

    def add_node_run(self, run_id: int, node: str, kind: str, attempt: int, status: str = "running",
                     input: str = "", output: str = "", error: str = "") -> int:
        now = datetime.now().isoformat()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO pipeline_node_runs (run_id, node, kind, attempt, status, input, output, error, started_at, "
                "finished_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, node, kind, attempt, status, input, output, error, now, None if status == "running" else now),
            )
            conn.commit()
            return cur.lastrowid

    def finish_node_run(self, node_run_id: int, status: str, output: str = "", error: str = "") -> None:
        with closing(self._connect()) as conn:
            conn.execute("UPDATE pipeline_node_runs SET status = ?, output = ?, error = ?, finished_at = ? WHERE id = ?",
                         (status, output, error, datetime.now().isoformat(), node_run_id))
            conn.commit()

    CCC_EVENTS_KEEP = 1000

    def add_ccc_event(self, name: str, data: dict, chain: list[str]) -> int | None:
        """Keep an event of ccc (ccc.ccc_events.emit) — only while a workflow that is on has a `ccc` trigger:
        its id, None when nobody listens."""
        with closing(self._connect()) as conn:
            listening = conn.execute("SELECT 1 FROM pipelines WHERE enabled AND definition LIKE ? LIMIT 1",
                                     ('%"type": "ccc"%',)).fetchone()
            if listening is None:
                return None
            cursor = conn.execute("INSERT INTO ccc_events (name, data, chain, at) VALUES (?, ?, ?, ?)",
                                  (name, json.dumps(data, ensure_ascii=False, default=str),
                                   json.dumps(chain), datetime.now().isoformat(timespec="seconds")))
            conn.execute("DELETE FROM ccc_events WHERE id NOT IN (SELECT id FROM ccc_events ORDER BY id DESC "
                         "LIMIT ?)", (self.CCC_EVENTS_KEEP,))
            conn.commit()
            return int(cursor.lastrowid)

    def ccc_events_after(self, after: int, limit: int = 200) -> list[dict]:
        """Events newer than id `after`, oldest first: {id, name, data, chain, at}."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM ccc_events WHERE id > ? ORDER BY id LIMIT ?", (after, limit)).fetchall()
        return [{"id": r["id"], "name": r["name"], "data": json.loads(r["data"]), "chain": json.loads(r["chain"]),
                 "at": r["at"]} for r in rows]

    def last_ccc_event_id(self) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT MAX(id) FROM ccc_events").fetchone()
        return int(row[0] or 0)

    def set_pipeline_origin(self, pipeline: str, url: str, ref: str, path: str, file: str, commit: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute("INSERT INTO pipeline_origins (pipeline, url, ref, path, file, commit_sha, installed_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(pipeline) DO UPDATE SET url = excluded.url, "
                         "ref = excluded.ref, path = excluded.path, file = excluded.file, "
                         "commit_sha = excluded.commit_sha, installed_at = excluded.installed_at",
                         (pipeline, url, ref, path, file, commit, datetime.now().isoformat(timespec="seconds")))
            conn.commit()

    def pipeline_origin(self, pipeline: str) -> dict | None:
        """{url, ref, path, file, commit, installed_at} of a workflow installed from git; None otherwise."""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM pipeline_origins WHERE pipeline = ?", (pipeline,)).fetchone()
        if row is None:
            return None
        return {"url": row["url"], "ref": row["ref"], "path": row["path"], "file": row["file"],
                "commit": row["commit_sha"], "installed_at": row["installed_at"]}

    def pipeline_origins(self) -> dict[str, dict]:
        with closing(self._connect()) as conn:
            names = [r[0] for r in conn.execute("SELECT pipeline FROM pipeline_origins")]
        return {name: self.pipeline_origin(name) for name in names}

    def get_trigger_state(self, pipeline: str, trigger: int) -> dict:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT state FROM pipeline_trigger_state WHERE pipeline = ? AND trigger = ?",
                               (pipeline, trigger)).fetchone()
            return json.loads(row["state"]) if row else {}

    def set_trigger_state(self, pipeline: str, trigger: int, state: dict) -> None:
        with closing(self._connect()) as conn:
            conn.execute("INSERT INTO pipeline_trigger_state (pipeline, trigger, state) VALUES (?, ?, ?) "
                         "ON CONFLICT(pipeline, trigger) DO UPDATE SET state = excluded.state",
                         (pipeline, trigger, json.dumps(state, ensure_ascii=False)))
            conn.commit()

    def find_node_run(self, node_run_id: int) -> NodeRun | None:
        return next((n for n in self._node_runs_where("id = ?", (node_run_id,))), None)

    def set_node_run_status(self, node_run_id: int, status: str, output: str = "") -> None:
        with closing(self._connect()) as conn:
            conn.execute("UPDATE pipeline_node_runs SET status = ?, output = ? WHERE id = ?",
                         (status, output, node_run_id))
            conn.commit()

    def node_runs(self, run_id: int) -> list[NodeRun]:
        return self._node_runs_where("run_id = ?", (run_id,))

    def _node_runs_where(self, where: str, args: tuple) -> list[NodeRun]:
        with closing(self._connect()) as conn:
            rows = conn.execute(f"SELECT * FROM pipeline_node_runs WHERE {where} ORDER BY id", args).fetchall()
            return [NodeRun(id=r["id"], run_id=r["run_id"], node=r["node"], kind=r["kind"], attempt=r["attempt"],
                            status=r["status"], input=r["input"], output=r["output"], error=r["error"],
                            started_at=datetime.fromisoformat(r["started_at"]),
                            finished_at=datetime.fromisoformat(r["finished_at"]) if r["finished_at"] else None)
                    for r in rows]

    # --- tool permission requests -------------------------------------------

    @staticmethod
    def _row_to_request(row: sqlite3.Row) -> PermissionRequest:
        return PermissionRequest(
            id=row["id"],
            queue_id=row["queue_id"],
            tool_name=row["tool_name"],
            input=json.loads(row["input_json"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            status=row["status"],
        )

    def create_permission_request(self, queue_id: int, tool_name: str, tool_input: dict,
                                  pid: int | None = None) -> PermissionRequest:
        """`pid`: the process that waits for the answer (ccc's MCP server), so that a request nobody waits for
        any more can be told (cancel_orphaned_permission_requests)."""
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO permission_requests (queue_id, tool_name, input_json, created_at, pid) "
                "VALUES (?, ?, ?, ?, ?)",
                (queue_id, tool_name, json.dumps(tool_input, ensure_ascii=False), datetime.now().isoformat(), pid),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM permission_requests WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self._row_to_request(row)

    def get_permission_request(self, request_id: int) -> PermissionRequest | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM permission_requests WHERE id = ?", (request_id,)).fetchone()
            return self._row_to_request(row) if row else None

    def pending_permission_requests(self, queue_id: int) -> list[PermissionRequest]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM permission_requests WHERE queue_id = ? AND status = 'pending' ORDER BY id",
                (queue_id,),
            ).fetchall()
            return [self._row_to_request(r) for r in rows]

    def queues_waiting_for_approval(self) -> set[int]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT DISTINCT queue_id FROM permission_requests WHERE status = 'pending'").fetchall()
            return {r[0] for r in rows}

    def decide_permission_request(self, request_id: int, allow: bool) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE permission_requests SET status = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
                ("allowed" if allow else "denied", datetime.now().isoformat(), request_id),
            )
            conn.commit()

    def pending_permission_request_pids(self, queue_id: int | None = None) -> list[tuple[int, int | None]]:
        """(request id, pid of the process waiting for it — None when not recorded) of the pending requests."""
        where, args = ("AND queue_id = ?", (queue_id,)) if queue_id is not None else ("", ())
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT id, pid FROM permission_requests WHERE status = 'pending' {where} ORDER BY id", args
            ).fetchall()
            return [(r["id"], r["pid"]) for r in rows]

    def always_allow_tool(self, queue_id: int, tool_name: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO permission_allow (queue_id, tool_name) VALUES (?, ?)", (queue_id, tool_name)
            )
            conn.commit()

    def is_tool_always_allowed(self, queue_id: int, tool_name: str) -> bool:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM permission_allow WHERE queue_id = ? AND tool_name = ?", (queue_id, tool_name)
            ).fetchone()
            return row is not None

    def mark_seen(self, queue_id: int) -> None:
        # Not updated_at: viewing isn't activity (recent_project_paths).
        try:
            with closing(self._connect()) as conn:
                conn.execute("UPDATE queues SET last_seen_at = ? WHERE id = ?", (datetime.now().isoformat(), queue_id))
                conn.commit()
        except sqlite3.OperationalError:
            # Only a "seen" marker, written from the TUI's event handlers: a
            # locked database must not crash the whole TUI over it; the next
            # refresh marks it again.
            logger.warning("mark_seen(%s) skipped: database is locked", queue_id)

    def set_live_busy(self, queue_id: int, busy: bool) -> None:
        """What an interactive conversation's Claude Code is doing right now
        (typed into its pane, not a queued prompt). Going from busy to idle
        is a finished piece of work: unseen_queue_ids() reports it."""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT live_busy FROM queues WHERE id = ?", (queue_id,)).fetchone()
            if row is None or bool(row[0]) == busy:
                return
            if busy:
                conn.execute("UPDATE queues SET live_busy = 1 WHERE id = ?", (queue_id,))
            else:
                conn.execute("UPDATE queues SET live_busy = 0, live_finished_at = ? WHERE id = ?",
                             (datetime.now().isoformat(), queue_id))
            conn.commit()

    def set_context(self, session_id: str, percent: float, tokens: int | None, window: int | None,
                    model: str | None = None) -> bool:
        """How full the context window of the conversation with this session
        is, and which model works on it (reported by Claude Code's status
        line). False when no conversation has the session."""
        with closing(self._connect()) as conn:
            cursor = conn.execute(
                "UPDATE queues SET context_percent = ?, context_tokens = ?, context_window = ?, "
                "context_model = COALESCE(?, context_model) WHERE session_id = ?",
                (percent, tokens, window, model, session_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def unseen_queue_ids(self) -> set[int]:
        """Queues with a run (or live work in their Claude Code) that
        finished after they were last viewed."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT DISTINCT q.id FROM queues q JOIN prompt_runs r ON r.queue_id = q.id "
                "WHERE r.finished_at IS NOT NULL AND (q.last_seen_at IS NULL OR r.finished_at > q.last_seen_at)"
            ).fetchall()
            live = conn.execute(
                "SELECT id FROM queues WHERE live_finished_at IS NOT NULL "
                "AND (last_seen_at IS NULL OR live_finished_at > last_seen_at)"
            ).fetchall()
            return {r[0] for r in rows} | {r[0] for r in live}

    def set_item_continue_on_retry(self, item_id: int, value: bool) -> None:
        with closing(self._connect()) as conn:
            conn.execute("UPDATE queue_items SET continue_on_retry = ? WHERE id = ?", (int(value), item_id))
            conn.commit()

    # Editing, rescheduling and removing a task are for one that still waits. The TUI / API look at its status
    # first, but the daemon may claim it right after that look: the condition is part of the UPDATE, so a task
    # that has started (or finished) is never rewritten or turned into "skipped". False = nothing was changed.

    def _update_pending_item(self, item_id: int, assignment: str, value) -> bool:
        with closing(self._connect()) as conn:
            changed = conn.execute(
                f"UPDATE queue_items SET {assignment} WHERE id = ? AND status = ?",
                (value, item_id, ItemStatus.PENDING.value),
            ).rowcount
            conn.commit()
        return bool(changed)

    def update_item_schedule(self, item_id: int, not_before: datetime | None) -> bool:
        return self._update_pending_item(item_id, "not_before = ?", not_before.isoformat() if not_before else None)

    def update_item_text(self, item_id: int, text: str) -> bool:
        return self._update_pending_item(item_id, "prompt_text = ?", text)

    def skip_item(self, item_id: int) -> bool:
        return self._update_pending_item(item_id, "status = ?", ItemStatus.SKIPPED.value)

    def move_item(self, item_id: int, delta: int) -> bool:
        """Swap a pending item with its pending neighbour (delta -1 = up,
        +1 = down). Returns False when it's already at that edge."""
        with closing(self._connect()) as conn:
            item = conn.execute("SELECT * FROM queue_items WHERE id = ?", (item_id,)).fetchone()
            if item is None:
                return False
            cmp, order = ("<", "DESC") if delta < 0 else (">", "ASC")
            other = conn.execute(
                f"SELECT * FROM queue_items WHERE queue_id = ? AND status = ? AND position {cmp} ? "
                f"ORDER BY position {order} LIMIT 1",
                (item["queue_id"], ItemStatus.PENDING.value, item["position"]),
            ).fetchone()
            if other is None:
                return False
            conn.execute("UPDATE queue_items SET position = ? WHERE id = ?", (other["position"], item["id"]))
            conn.execute("UPDATE queue_items SET position = ? WHERE id = ?", (item["position"], other["id"]))
            conn.commit()
            return True

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            conn.commit()

    def delete_setting_if(self, key: str, value: str) -> bool:
        """Delete a setting only while it still has this value; True when this call did.
        Of two processes trying at once, exactly one gets True."""
        with closing(self._connect()) as conn:
            deleted = conn.execute("DELETE FROM settings WHERE key = ? AND value = ?", (key, value)).rowcount
            conn.commit()
        return bool(deleted)

    @staticmethod
    def _row_to_device(row: sqlite3.Row) -> Device:
        return Device(
            id=row["id"], name=row["name"], token_sha256=row["token_sha256"],
            created_at=datetime.fromisoformat(row["created_at"]),
            last_seen_at=datetime.fromisoformat(row["last_seen_at"]) if row["last_seen_at"] else None,
            last_ip=row["last_ip"],
            revoked_at=datetime.fromisoformat(row["revoked_at"]) if row["revoked_at"] else None,
            revoked_by=row["revoked_by"] or "",
        )

    def add_device(self, name: str, token_sha256: str) -> Device:
        with closing(self._connect()) as conn:
            cursor = conn.execute(
                "INSERT INTO devices (name, token_sha256, created_at) VALUES (?, ?, ?)",
                (name, token_sha256, datetime.now().isoformat()),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM devices WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return self._row_to_device(row)

    def list_devices(self, include_revoked: bool = False) -> list[Device]:
        """The devices signed in; with include_revoked also the signed-out ones (history)."""
        where = "" if include_revoked else "WHERE revoked_at IS NULL"
        with closing(self._connect()) as conn:
            rows = conn.execute(f"SELECT * FROM devices {where} ORDER BY id").fetchall()
        return [self._row_to_device(row) for row in rows]

    def device_by_token(self, token_sha256: str) -> Device | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM devices WHERE token_sha256 = ? AND revoked_at IS NULL", (token_sha256,)).fetchone()
        return self._row_to_device(row) if row else None

    def device_by_id(self, device_id: int) -> Device | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
        return self._row_to_device(row) if row else None

    def device_rights(self, device_id: int) -> dict | None:
        """A device's row of device_rights (ccc.device_rights) as a dict; None = none set (admin)."""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM device_rights WHERE device_id = ?", (device_id,)).fetchone()
        return dict(row) if row else None

    def set_device_rights(self, device_id: int, values: dict | None) -> None:
        """Keep a device's rights (the columns of device_rights but device_id); None removes them (admin)."""
        with closing(self._connect()) as conn:
            if values is None:
                conn.execute("DELETE FROM device_rights WHERE device_id = ?", (device_id,))
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO device_rights (device_id, restricted, folders, conversations, accounts, "
                    "can_create) VALUES (?, ?, ?, ?, ?, ?)",
                    (device_id, int(values["restricted"]), values["folders"], values["conversations"],
                     values["accounts"], int(values["can_create"])))
            conn.commit()

    def touch_device(self, device_id: int, ip: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute("UPDATE devices SET last_seen_at = ?, last_ip = ? WHERE id = ?",
                         (datetime.now().isoformat(), ip, device_id))
            conn.commit()

    AUDIT_KEEP = 5000  # entries of known devices
    AUDIT_KEEP_STRANGERS = 1000  # entries without a device (wrong tokens, pairing): a scan must not push the rest out

    def add_audit(self, device_id: int | None, device_name: str, ip: str, method: str, path: str, status: int,
                  detail: str = "") -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO api_audit (at, device_id, device_name, ip, method, path, status, detail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (datetime.now().isoformat(), device_id, device_name, ip, method, path, status, detail))
            if device_id is None:
                keep, where = self.AUDIT_KEEP_STRANGERS, "device_id IS NULL"
            else:
                keep, where = self.AUDIT_KEEP, "device_id IS NOT NULL"
            conn.execute(f"DELETE FROM api_audit WHERE {where} AND id NOT IN "
                         f"(SELECT id FROM api_audit WHERE {where} ORDER BY id DESC LIMIT ?)", (keep,))
            conn.commit()

    def list_audit(self, limit: int = 100) -> list[dict]:
        """The newest entries first."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM api_audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    NOTIFICATIONS_KEEP = 500  # the newest ones; older ones go

    def add_notification(self, text: str, category: str = "") -> int:
        """A new notification (ccc.notify): its id."""
        with closing(self._connect()) as conn:
            cursor = conn.execute("INSERT INTO notifications (at, category, text) VALUES (?, ?, ?)",
                                  (datetime.now().isoformat(timespec="seconds"), category or "", text))
            conn.execute("DELETE FROM notifications WHERE id NOT IN "
                         "(SELECT id FROM notifications ORDER BY id DESC LIMIT ?)", (self.NOTIFICATIONS_KEEP,))
            conn.commit()
            found = int(cursor.lastrowid)
        from ccc import ccc_events

        ccc_events.emit(self, "notification", {"id": found, "category": category or "", "text": text})
        return found

    def list_notifications(self, after: int | None = None, limit: int = 200) -> list[dict]:
        """With `after`: the ones newer than that id, oldest first. Without: the newest `limit`, newest first."""
        with closing(self._connect()) as conn:
            if after is not None:
                rows = conn.execute("SELECT * FROM notifications WHERE id > ? ORDER BY id LIMIT ?",
                                    (after, limit)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{**dict(row), "read": bool(row["read"])} for row in rows]

    def last_notification_id(self) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT MAX(id) AS last FROM notifications").fetchone()
        return int(row["last"] or 0)

    def unread_notifications(self) -> int:
        with closing(self._connect()) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM notifications WHERE read = 0").fetchone()[0])

    def mark_notifications_read(self, ids: list[int] | None = None) -> int:
        """These ones (every one when None) read; how many were unread."""
        with closing(self._connect()) as conn:
            if ids is None:
                changed = conn.execute("UPDATE notifications SET read = 1 WHERE read = 0").rowcount
            else:
                marks = ",".join("?" * len(ids)) or "NULL"
                changed = conn.execute(f"UPDATE notifications SET read = 1 WHERE read = 0 AND id IN ({marks})",
                                       ids).rowcount
            conn.commit()
        return changed

    def delete_notifications(self, ids: list[int] | None = None) -> int:
        """These ones (every one when None) gone; how many."""
        with closing(self._connect()) as conn:
            if ids is None:
                deleted = conn.execute("DELETE FROM notifications").rowcount
            else:
                marks = ",".join("?" * len(ids)) or "NULL"
                deleted = conn.execute(f"DELETE FROM notifications WHERE id IN ({marks})", ids).rowcount
            conn.commit()
        return deleted

    @staticmethod
    def _revoke(conn: sqlite3.Connection, by: str, where: str, args: tuple = ()) -> int:
        """Sign out the active devices that match `where`: the row stays (when and how: `by`), the token stops
        working and is overwritten. How many it were."""
        return conn.execute(
            "UPDATE devices SET revoked_at = ?, revoked_by = ?, token_sha256 = 'revoked-' || id "
            f"WHERE revoked_at IS NULL AND {where}", (datetime.now().isoformat(), by, *args)).rowcount

    def revoke_device(self, device_id: int, by: str) -> bool:
        """Sign an active device out (see _revoke). False when there is no such active device."""
        with closing(self._connect()) as conn:
            changed = self._revoke(conn, by, "id = ?", (device_id,))
            conn.commit()
        return bool(changed)

    def revoke_inactive_devices(self, days: int, by: str) -> list[int]:
        """Sign out the devices not seen for `days` (a never-seen one counts from its pairing): an uninstalled
        app cannot tell the server, so silence is the only sign. Returns their ids; the rows stay as history."""
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()
        with closing(self._connect()) as conn:
            ids = [row["id"] for row in conn.execute(
                "SELECT id FROM devices WHERE revoked_at IS NULL AND COALESCE(last_seen_at, created_at) < ?", (cutoff,))]
            for device_id in ids:
                self._revoke(conn, by, "id = ?", (device_id,))
            conn.commit()
        return ids

    def mark_streaming(self, device_id: int, ip: str) -> None:
        """The device opened the events connection: it is in touch right now (last seen, address). (An older
        ccc also set a `streams` column here; nothing ever read it — a database that has it just keeps it.)"""
        self.touch_device(device_id, ip)

    def revoke_all_devices(self, by: str) -> None:
        with closing(self._connect()) as conn:
            self._revoke(conn, by, "1")
            conn.commit()

    def set_item_status(self, item_id: int, status: ItemStatus) -> None:
        with closing(self._connect()) as conn:
            conn.execute("UPDATE queue_items SET status = ? WHERE id = ?", (status.value, item_id))
            conn.commit()

    def release_claimed_item(self, item_id: int) -> bool:
        """Give back an item its claimer could not start on: 'running' → 'pending' again, and its queue from
        'running' to idle. Only this one item, and only while it is still 'running'. False when it wasn't."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "UPDATE queue_items SET status = ? WHERE id = ? AND status = ? RETURNING queue_id",
                (ItemStatus.PENDING.value, item_id, ItemStatus.RUNNING.value),
            ).fetchone()
            if row is not None:
                conn.execute(
                    "UPDATE queues SET status = ? WHERE id = ? AND status = ?",
                    (QueueStatus.IDLE.value, row["queue_id"], QueueStatus.RUNNING.value),
                )
            conn.commit()
            return row is not None

    def reset_running_items_to_pending(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE queue_items SET status = ? WHERE status = ?",
                (ItemStatus.PENDING.value, ItemStatus.RUNNING.value),
            )
            conn.execute(
                "UPDATE queues SET status = ? WHERE status = ?",
                (QueueStatus.IDLE.value, QueueStatus.RUNNING.value),
            )
            conn.commit()

    def insert_prompt_run(self, run: PromptRun) -> int:
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO prompt_runs (queue_id, queue_item_id, prompt_text, started_at, finished_at, "
                "status, cost_usd, input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens, "
                "duration_ms, num_turns, result_text, error_text, git_commit, git_note, review_id, workflow_run_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run.queue_id,
                    run.queue_item_id,
                    run.prompt_text,
                    run.started_at.isoformat(),
                    run.finished_at.isoformat() if run.finished_at else None,
                    run.status.value,
                    run.cost_usd,
                    run.input_tokens,
                    run.output_tokens,
                    run.cache_read_tokens,
                    run.cache_creation_tokens,
                    run.duration_ms,
                    run.num_turns,
                    run.result_text,
                    run.error_text,
                    run.git_commit,
                    run.git_note,
                    run.review_id,
                    run.workflow_run_id,
                ),
            )
            conn.commit()
            return cur.lastrowid

    def insert_run_model_usage(
        self,
        prompt_run_id: int,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_read_tokens: int = 0,
        cache_creation_tokens: int = 0,
    ) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO run_model_usage (prompt_run_id, model, input_tokens, output_tokens, "
                "cache_read_tokens, cache_creation_tokens) VALUES (?, ?, ?, ?, ?, ?)",
                (prompt_run_id, model, input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens),
            )
            conn.commit()

    def record_model_usage(self, prompt_run_id: int, model_usage: dict[str, dict[str, int]]) -> None:
        """The per-model tokens of one run as the runner reports them (RunResult.model_usage): the one place
        a task's run and a one-shot agent's (review, workflow step) save them the same way."""
        for model, tokens in model_usage.items():
            self.insert_run_model_usage(
                prompt_run_id, model,
                input_tokens=tokens.get("input_tokens", 0), output_tokens=tokens.get("output_tokens", 0),
                cache_read_tokens=tokens.get("cache_read_tokens", 0),
                cache_creation_tokens=tokens.get("cache_creation_tokens", 0),
            )

    def run_summary_since(self, since: datetime) -> dict:
        """Tasks that finished since `since`: how many, in how many conversations, how many succeeded, the cost."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS runs, COUNT(DISTINCT queue_id) AS queues, "
                "COALESCE(SUM(status = 'success'), 0) AS success, COALESCE(SUM(cost_usd), 0) AS cost "
                "FROM prompt_runs WHERE finished_at >= ?", (since.isoformat(),)).fetchone()
        return {"runs": row["runs"], "queues": row["queues"], "success": row["success"], "cost": row["cost"]}

    def recent_runs(self, limit: int = 20) -> list[PromptRun]:
        """The latest runs of every conversation, newest first (the Dashboard's activity)."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM prompt_runs ORDER BY COALESCE(finished_at, started_at) DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [self._row_to_run(r) for r in rows]

    def pending_permission_requests_all(self) -> list[PermissionRequest]:
        """Every tool call that waits for your approval, oldest first."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM permission_requests WHERE status = 'pending' ORDER BY id").fetchall()
            return [self._row_to_request(r) for r in rows]

    def runs_for_queue(self, queue_id: int) -> list[PromptRun]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM prompt_runs WHERE queue_id = ? ORDER BY started_at DESC", (queue_id,)
            ).fetchall()
            return [self._row_to_run(r) for r in rows]

    def failed_runs_for_queue(self, queue_id: int, limit: int = 5) -> list[PromptRun]:
        """The latest runs that did not succeed (error or rate limit), newest first."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM prompt_runs WHERE queue_id = ? AND status != ? ORDER BY started_at DESC LIMIT ?",
                (queue_id, RunStatus.SUCCESS.value, limit),
            ).fetchall()
            return [self._row_to_run(r) for r in rows]

    def failed_run_count(self, queue_id: int, since: str) -> int:
        """How many runs since `since` (ISO time) did not succeed."""
        with closing(self._connect()) as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM prompt_runs WHERE queue_id = ? AND status != ? AND started_at >= ?",
                (queue_id, RunStatus.SUCCESS.value, since),
            ).fetchone()[0]

    def daily_token_totals(self, days: int = 30) -> list[tuple[str, int]]:
        """Total tokens (input+output+cache_read+cache_creation) per day —
        a more honest usage indicator than cost_usd for a subscription
        plan, since it reflects the same pool the account's usage limit
        actually draws from, not a notional per-token dollar price."""
        # The local day, as the stored times are: SQLite's date('now') is UTC, a day off around midnight.
        since = (datetime.now().date() - timedelta(days=days)).isoformat()
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT day, SUM(t) FROM ({_token_rows()}) WHERE day >= ? GROUP BY day ORDER BY day", (since,)
            ).fetchall()
            return [(r[0], r[1] or 0) for r in rows]

    def insert_session_usage(self, queue_id: int, records) -> int:
        """Store model replies of an interactive session (see
        session_usage); a reply already stored is ignored. Returns how many
        were new."""
        with closing(self._connect()) as conn:
            before = conn.total_changes
            conn.executemany(
                "INSERT OR IGNORE INTO session_usage (queue_id, message_id, model, at, input_tokens, output_tokens, "
                "cache_read_tokens, cache_creation_tokens) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (queue_id, r.message_id, r.model, r.at.isoformat(), r.input_tokens, r.output_tokens,
                     r.cache_read_tokens, r.cache_creation_tokens)
                    for r in records
                ],
            )
            conn.commit()
            return conn.total_changes - before

    def queue_token_total(self, queue_id: int, day=None) -> int:
        """All tokens a conversation used — headless runs plus replies of its
        remote-control session — optionally only on one day. From the same rows as token_entries()."""
        sql = f"SELECT SUM(t) FROM ({_token_rows(' WHERE r.queue_id = ?', ' WHERE queue_id = ?')})"
        args: tuple = (queue_id,) * 3
        if day is not None:
            sql, args = sql + " WHERE day = ?", (*args, day.isoformat())
        with closing(self._connect()) as conn:
            return conn.execute(sql, args).fetchone()[0] or 0

    # --- token history (see token_stats) -------------------------------------

    def token_entries(self, start: str | None = None, end: str | None = None) -> list[tuple[str, int, str, int]]:
        """(day "YYYY-MM-DD", queue_id, model, tokens) per day, conversation
        and model, from headless runs (per model; runs without a per-model
        breakdown as "unknown") and remote-control replies. start/end are
        "YYYY-MM-DD", end exclusive."""
        sql = (f"SELECT day, queue_id, model, SUM(t) FROM ({_token_rows()})"
               " WHERE t > 0 AND day >= ? AND day < ? GROUP BY day, queue_id, model ORDER BY day")
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, (start or "0000", end or "9999")).fetchall()
            return [(r[0], r[1], r[2], r[3]) for r in rows]

    def run_status_counts(self, start: str | None = None, end: str | None = None) -> dict[int, tuple[int, int, int]]:
        """{queue_id: (success, errors, rate_limited)} of runs started in [start, end)."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT queue_id, SUM(status = ?), SUM(status = ?), SUM(status = ?) FROM prompt_runs "
                "WHERE substr(started_at, 1, 10) >= ? AND substr(started_at, 1, 10) < ? GROUP BY queue_id",
                (RunStatus.SUCCESS.value, RunStatus.ERROR.value, RunStatus.RATE_LIMITED.value,
                 start or "0000", end or "9999"),
            ).fetchall()
            return {r[0]: (r[1] or 0, r[2] or 0, r[3] or 0) for r in rows}

    def conversation_names(self) -> dict[int, tuple[str, bool]]:
        """{queue_id: (name, deleted)} for current and deleted conversations."""
        with closing(self._connect()) as conn:
            names = {r[0]: (r[1], True) for r in conn.execute("SELECT queue_id, name FROM deleted_queues")}
            names.update({r[0]: (r[1], False) for r in conn.execute("SELECT id, name FROM queues")})
            return names

    def blocked_seconds_total(self) -> float:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT SUM((julianday(finished_at) - julianday(started_at)) * 86400) "
                "FROM prompt_runs WHERE status = ? AND finished_at IS NOT NULL",
                (RunStatus.RATE_LIMITED.value,),
            ).fetchone()
            return row[0] or 0.0

    @staticmethod
    def _row_to_queue(row: sqlite3.Row) -> Queue:
        return Queue(
            id=row["id"],
            name=row["name"],
            project_path=row["project_path"],
            session_id=row["session_id"],
            status=QueueStatus(row["status"]),
            next_retry_at=datetime.fromisoformat(row["next_retry_at"]) if row["next_retry_at"] else None,
            last_error=row["last_error"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            always_resume=bool(row["always_resume"]),
            delivery_mode=DeliveryMode(row["delivery_mode"]),
            launch_flags=json.loads(row["launch_flags"]) if row["launch_flags"] else None,
            first_run_flags=json.loads(row["first_run_flags"]) if row["first_run_flags"] else None,
            auto_continue=bool(row["auto_continue"]),
            paused=bool(row["paused"]),
            archived=bool(row["archived"]),
            last_seen_at=datetime.fromisoformat(row["last_seen_at"]) if row["last_seen_at"] else None,
            remote_control_url=row["remote_control_url"],
            routine_id=row["routine_id"],
            live_busy=bool(row["live_busy"]),
            context_percent=row["context_percent"],
            context_tokens=row["context_tokens"],
            context_window=row["context_window"],
            context_model=row["context_model"],
            profile=row["profile"] or "",
            parent_id=row["parent_id"],
            agent_depth=row["agent_depth"] or 0,
            switch_to=row["switch_to"],
            switch_account=None if row["switch_account"] is None else bool(row["switch_account"]),
        )

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> QueueItem:
        return QueueItem(
            id=row["id"],
            queue_id=row["queue_id"],
            prompt_text=row["prompt_text"],
            position=row["position"],
            status=ItemStatus(row["status"]),
            added_at=datetime.fromisoformat(row["added_at"]),
            continue_on_retry=bool(row["continue_on_retry"]),
            not_before=datetime.fromisoformat(row["not_before"]) if row["not_before"] else None,
            routine_id=row["routine_id"],
            model=row["model"],
        )

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> PromptRun:
        return PromptRun(
            id=row["id"],
            queue_id=row["queue_id"],
            queue_item_id=row["queue_item_id"],
            prompt_text=row["prompt_text"],
            started_at=datetime.fromisoformat(row["started_at"]),
            finished_at=datetime.fromisoformat(row["finished_at"]) if row["finished_at"] else None,
            status=RunStatus(row["status"]),
            cost_usd=row["cost_usd"],
            input_tokens=row["input_tokens"],
            output_tokens=row["output_tokens"],
            cache_read_tokens=row["cache_read_tokens"],
            cache_creation_tokens=row["cache_creation_tokens"],
            duration_ms=row["duration_ms"],
            num_turns=row["num_turns"],
            result_text=row["result_text"],
            error_text=row["error_text"],
            git_commit=row["git_commit"],
            git_note=row["git_note"],
            review_id=row["review_id"],
            workflow_run_id=row["workflow_run_id"],
        )
