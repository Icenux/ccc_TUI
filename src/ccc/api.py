"""ccc's HTTP API, for the Android app (github.com/Icenux/ccc_android): the conversations, their
messages, sending one, approvals, a new conversation, usage limits, and a
stream of changes. Like the TUI it's just another reader / writer of the
ccc database — the daemon does the work.

It listens on 127.0.0.1 only; `tailscale serve` puts it on the tailnet
with HTTPS (see help/android-api.md). Every request needs the token
(`Authorization: Bearer …`, `ccc api token`), so another program on the
machine or a tailnet device of someone else can't use it. The database
keeps only the token's SHA-256 (it's readable by other users of the
machine), so the token is shown once, when it's made. Every device (a
phone) has its own token; it's checked against the database on every
request, so a device taken off the list is locked out at once — its
open event stream too.

Standard library only (http.server), like the ccc MCP server: no web
framework to install for a handful of JSON endpoints.

GET  /api/v1/health                       {"ok": true} — the one other request without a token: tells the pairing (ccc.pairing) the API is up
GET  /api/v1/status                       daemon, counts, language, the update found, whether a restart is needed
GET  /api/v1/conversations[?archived=1]   the list, with groups, each folder's git state and the latest goal loop
GET  /api/v1/conversations/{id}           one, with its queued messages and approvals
GET  /api/v1/conversations/{id}/messages  the transcript (?after=N new ones, ?before=N older, ?limit=)
POST /api/v1/conversations/{id}/messages  {"text", "images": [base64]}: queue a message, with up to 4 images (PNG, JPEG, GIF, WebP, 5 MB each)
GET  /api/v1/conversations/{id}/images/{name}  an image sent in the conversation (a message's "image_files")
GET  /api/v1/conversations/{id}/messages/{index}/images/{n}  a picture of a transcript event (its "images": how many)
POST /api/v1/conversations/{id}/retry     retry / resume a blocked or paused one
POST /api/v1/conversations/{id}/seen      mark it read
DELETE /api/v1/conversations/{id}         delete it from ccc (not while it runs)
POST /api/v1/conversations/{id}/archive   {"archived": bool}
POST /api/v1/conversations/{id}/group     {"name": "…" | null}: its own group
GET  /api/v1/conversations/{id}/export    as Markdown, secrets masked
GET  /api/v1/conversations/{id}/files?q=  files of its folder for an @-mention
POST /api/v1/conversations                start one (as the New conversation window)
GET  /api/v1/conversations/{id}/tasks     its task queue; POST adds {"text", "when"}
POST /api/v1/tasks/{id}                   {"text"} / {"when"}; DELETE removes it; POST tasks/{id}/move {"delta"}
POST /api/v1/conversations/{id}/switches  {"paused"} / {"auto_continue"} / {"switch_account": true|false|null}
POST /api/v1/accounts/switch-at-limit     {"on"}: may ccc move conversations to another account at a usage limit
POST /api/v1/conversations/{id}/account   {"account"}: move it to another Claude account, with its whole history (#416)
GET  /api/v1/conversations/{id}/overview  at a glance: now, changes, usage, errors
GET  /api/v1/groups                       grouping mode and own groups; POST groups/rename, groups/delete
GET  /api/v1/search?q=                    search every conversation
POST /api/v1/update                       update ccc to the release found (GET /status says which)
POST /api/v1/restart                      restart ccc's services (GET /status says restart_needed after an upgrade)
GET  /api/v1/waiting                      conversations that need you (Alt+N)
GET  /api/v1/prompt-presets               the preset prompts (Alt+1 … 9)
POST /api/v1/pair                         {"code", "name"}: the one request without a token — trades a pairing code (ccc.pairing) for a device and its token
GET  /api/v1/devices                      the caller's own device ("current": true); the others are managed on the computer
POST /api/v1/conversations/{id}/rename   {"name"}: rename a conversation
GET  /api/v1/notes (and POST, /notes/item, /notes/rename)   ccc's own Markdown notes (#223) — see ccc.api_notes
GET  /api/v1/pipelines (…/runs, POST …/run; /pipeline-runs/{id}, POST …/stop, …/answer)   workflows (#435) — see ccc.api_pipelines
DELETE /api/v1/devices/{id}               sign the caller's own device out; the row stays as history
GET  /api/v1/launch-presets               New conversation presets and the last choice
GET  /api/v1/sessions?path=               Claude Code sessions of a folder (to resume one)
GET  /api/v1/mcp-servers?path=            names of the MCP servers configured for a folder (to choose from)
GET  /api/v1/plugins                      installed Claude Code plugins and which ones are on by default
                                          (these three and /agents take ?account=: the Claude account asked about)
GET  /api/v1/agents?path=                 Claude Code subagents (.claude/agents of the folder, ~/.claude/agents); create, change, remove
                                          and the templates: see ccc.api_subagents
GET  /api/v1/conversations/{id}/subagents[/{agent}]  what the conversation's subagents did (runs, steps, tokens): see
                                          ccc.api_subagent_runs
GET  /api/v1/permissions                  every approval waiting
POST /api/v1/permissions/{id}             {"decision": "allow" | "always" | "deny"}
GET  /api/v1/usage                        Claude usage limits
GET  /api/v1/projects                     recently used folders
GET  /api/v1/launch-options               what a new conversation can be started with
GET  /api/v1/events                       Server-Sent Events: "changed" with what changed (conversations, removed; update, pipelines)
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ccc import agents, goals, groups, i18n, launch_options, mcp_servers, overview, pipelines, plugins, profiles, statusline, updates
from ccc.api_agents import AgentEndpoints
from ccc.api_notes import NoteEndpoints
from ccc.api_pipelines import PipelineEndpoints
from ccc.api_subagent_runs import SubagentRunEndpoints
from ccc.api_subagents import SubagentEndpoints
from ccc import api_audit, api_rights, api_scope, device_rights, images
from ccc.api_common import ApiError, account_of, fingerprint, flag_of, ids_of, int_of, iso, route, text_of
from ccc.api_views import ViewEndpoints
from ccc.heartbeat import daemon_alive
from ccc.i18n import _
from ccc.models import REVOKED_BY_APP, REVOKED_BY_COMPUTER, REVOKED_BY_INACTIVE, REVOKED_BY_TOKEN, DeliveryMode, Device, ItemStatus, QueueStatus
from ccc.orchestrator import send_message, start_conversation
from ccc.storage import ArchivedConversationError, Storage
from ccc.transcript import TranscriptEvent, find_transcript_path, parse_transcript_events

logger = logging.getLogger(__name__)

PREFIX = "/api/v1"
# A device's "last seen" is written at most this often (every request would write).
SEEN_SECONDS = 30.0
ORIGINAL_NAME = "Token"
CALLER = "_device"  # the device making the request, put in the query by the handler
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8737
MAX_BODY = 1024 * 1024
# A message may carry images (ccc_android#113): base64 of images.MAX_PER_MESSAGE × images.MAX_BYTES and its text.
MAX_MESSAGE_BODY = images.MAX_PER_MESSAGE * images.MAX_BYTES * 4 // 3 + MAX_BODY
_MESSAGE_PATH = re.compile(r"/api/v1/conversations/\d+/messages")


@dataclass
class RawBody:
    """An answer that is a file, not JSON: an image of a conversation."""
    data: bytes
    content_type: str
MESSAGES_LIMIT = 200
MESSAGES_MAX = 1000  # however many are asked for (the app asks for 100)
DEVICE_NAME_LENGTH = 60
EVENTS_POLL_SECONDS = 1.0
EVENTS_KEEPALIVE_SECONDS = 15.0
EVENTS_TOUCH_SECONDS = 30.0  # while the connection is open the device is "seen" this often
# A conversation without a transcript yet: look for it again after this.
TRANSCRIPT_LOOKUP_SECONDS = 10.0
# The parsed transcripts kept in memory: the conversations read last. An older one is read again from its
# file when it is opened (the events carry the tools' whole inputs — every conversation ever opened would
# stay in memory for as long as the API runs).
TRANSCRIPTS_KEPT = 12
DECISIONS = ("allow", "always", "deny")


def add_device(storage: Storage, name: str) -> tuple[Device, str]:
    """A device with a token of its own. Only the
    token's SHA-256 is kept, so this is the one time it can be shown."""
    value = secrets.token_urlsafe(32)
    return storage.add_device(name.strip() or ORIGINAL_NAME, fingerprint(value)), value


def new_token(storage: Storage, name: str = ORIGINAL_NAME) -> str:
    """A single new token: every device is signed out, this is the one left."""
    storage.revoke_all_devices(REVOKED_BY_TOKEN)
    return add_device(storage, name)[1]


def has_token(storage: Storage) -> bool:
    return bool(storage.list_devices())


def revoked_label(device: Device, short: bool = False) -> str:
    """How a signed-out device was signed out, for the TUI (short: a table cell) and `ccc api devices --all`."""
    if short:
        return {REVOKED_BY_APP: _("in the app"), REVOKED_BY_COMPUTER: _("on the computer"),
                REVOKED_BY_TOKEN: _("new token"), REVOKED_BY_INACTIVE: _("not seen for a long time, probably uninstalled")}.get(device.revoked_by, "")
    return {
        REVOKED_BY_APP: _("signed out in the app"),
        REVOKED_BY_COMPUTER: _("signed out on the computer"),
        REVOKED_BY_TOKEN: _("token replaced (ccc api token --new)"),
        REVOKED_BY_INACTIVE: _("not seen for 30 days, probably uninstalled"),
    }.get(device.revoked_by, _("signed out"))


LOOPBACK = ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def client_ip(peer: str, forwarded_for: str) -> str:
    """The phone's address. Behind `tailscale serve` every connection comes
    from the proxy on this computer (127.0.0.1), which names the phone in
    X-Forwarded-For; that header counts only from a loopback peer (anyone else
    could write whatever they like), and its last entry is the proxy's own."""
    if peer in LOOPBACK:
        last = forwarded_for.split(",")[-1].strip()
        if last:
            return last
    return peer


def authenticate(storage: Storage, given: str) -> Device | None:
    return storage.device_by_token(fingerprint(given)) if given else None


def token_valid(storage: Storage, given: str) -> bool:
    return authenticate(storage, given) is not None


def _device_name(text: str) -> str:
    """A device's name as it is kept: it comes from the phone and is shown in the TUI, the terminal
    (`ccc api devices`) and notifications — printable and short (api_audit.clean), as in the log."""
    return api_audit.clean(text.strip(), DEVICE_NAME_LENGTH).strip()


GIT_SECONDS = 15.0
UPDATE_KEY = -1  # the snapshot's entry for "a new ccc version", beside the conversations' ids
PIPELINES_KEY = -2  # … and for the workflows and their runs (#435)


@dataclass
class _Transcript:
    path: Path | None = None
    looked_up: float = 0.0
    offset: int = 0
    events: list[TranscriptEvent] = field(default_factory=list)


class Api(AgentEndpoints, SubagentEndpoints, SubagentRunEndpoints, ViewEndpoints, NoteEndpoints, PipelineEndpoints):
    """The endpoints without HTTP: route() takes a request and returns
    (status, JSON-able body), raising ApiError for an error."""

    def __init__(self, storage: Storage):
        self.storage = storage
        self._lock = threading.Lock()
        self._transcripts: dict[str, _Transcript] = {}
        self._git: dict[str, tuple[float, object]] = {}  # folder -> (when, gitops.WorkStatus | None)
        self._routes = self._route_table()

    # --- routing -------------------------------------------------------------

    def _route_table(self) -> list[tuple[str, re.Pattern, HTTPStatus, object]]:
        """Every route (api_common.route); the agents' and the views' come
        from their own modules."""
        ok = route
        return [
            ok(r"/status", lambda ids, q, b: self.status()),
            ok(r"/me", lambda ids, q, b: self.me(int_of(q, CALLER))),
            ok(r"/update", lambda ids, q, b: self.update_apply(), "POST"),
            ok(r"/restart", lambda ids, q, b: self.restart(), "POST"),
            ok(r"/conversations", lambda ids, q, b: self.conversations(archived=q.get("archived") in ("1", "true"))),
            ok(r"/conversations", lambda ids, q, b: self.create(b), "POST", HTTPStatus.CREATED),
            ok(r"/conversations/(\d+)", lambda ids, q, b: self.conversation(*ids)),
            ok(r"/conversations/(\d+)", lambda ids, q, b: self.delete(*ids), "DELETE"),
            ok(r"/conversations/(\d+)/messages", lambda ids, q, b: self.messages(
                *ids, after=int_of(q, "after"), before=int_of(q, "before"), limit=int_of(q, "limit") or MESSAGES_LIMIT)),
            ok(r"/conversations/(\d+)/messages", lambda ids, q, b: self.send(*ids, b), "POST", HTTPStatus.CREATED),
            ok(r"/conversations/(\d+)/images/([0-9a-f]{32}\.(?:png|jpg|gif|webp))", lambda ids, q, b: self.image(*ids)),
            ok(r"/conversations/(\d+)/messages/(\d+)/images/(\d+)", lambda ids, q, b: self.transcript_image(*ids)),
            ok(r"/conversations/(\d+)/retry", lambda ids, q, b: self.retry(*ids), "POST"),
            ok(r"/conversations/(\d+)/seen", lambda ids, q, b: self.seen(*ids), "POST"),
            ok(r"/conversations/(\d+)/rename", lambda ids, q, b: self.rename(*ids, b), "POST"),
            ok(r"/conversations/(\d+)/archive", lambda ids, q, b: self.archive(*ids, b), "POST"),
            ok(r"/conversations/(\d+)/group", lambda ids, q, b: self.set_group(*ids, b), "POST"),
            ok(r"/conversations/(\d+)/export", lambda ids, q, b: self.export(*ids)),
            ok(r"/conversations/(\d+)/files", lambda ids, q, b: self.files(*ids, q.get("q", ""))),
            ok(r"/conversations/(\d+)/commands", lambda ids, q, b: self.slash_commands(*ids)),
            ok(r"/conversations/(\d+)/tasks", lambda ids, q, b: self.tasks(*ids)),
            ok(r"/conversations/(\d+)/tasks", lambda ids, q, b: self.add_task(*ids, b), "POST", HTTPStatus.CREATED),
            ok(r"/conversations/(\d+)/switches", lambda ids, q, b: self.switches(*ids, b), "POST"),
            ok(r"/conversations/(\d+)/account", lambda ids, q, b: self.switch_account(*ids, b), "POST"),
            ok(r"/conversations/(\d+)/overview", lambda ids, q, b: self.overview(*ids)),
            ok(r"/tasks/(\d+)", lambda ids, q, b: self.edit_task(*ids, b), "POST"),
            ok(r"/tasks/(\d+)", lambda ids, q, b: self.remove_task(*ids), "DELETE"),
            ok(r"/tasks/(\d+)/move", lambda ids, q, b: self.move_task(*ids, b), "POST"),
            ok(r"/groups", lambda ids, q, b: self.groups()),
            ok(r"/groups/rename", lambda ids, q, b: self.rename_group(b), "POST"),
            ok(r"/groups/delete", lambda ids, q, b: self.delete_group(b), "POST"),
            ok(r"/permissions", lambda ids, q, b: self.permissions()),
            ok(r"/permissions/(\d+)", lambda ids, q, b: self.decide(*ids, b), "POST"),
            ok(r"/search", lambda ids, q, b: self.search(q.get("q", ""))),
            ok(r"/waiting", lambda ids, q, b: self.waiting()),
            ok(r"/usage", lambda ids, q, b: self.usage(q.get("account"))),
            ok(r"/projects", lambda ids, q, b: self.projects()),
            ok(r"/sessions", lambda ids, q, b: self.sessions(q.get("path", ""), q.get("account"))),
            ok(r"/mcp-servers", lambda ids, q, b: self.mcp_servers(q.get("path", ""), q.get("account"))),
            ok(r"/plugins", lambda ids, q, b: self.plugins(q.get("account"))),
            ok(r"/launch-options", lambda ids, q, b: self.launch_options()),
            ok(r"/accounts", lambda ids, q, b: self.accounts()),
            ok(r"/accounts/statusline", lambda ids, q, b: self.connect_statusline(b), "POST"),
            ok(r"/accounts/switch-at-limit", lambda ids, q, b: self.switch_at_limit(b), "POST"),
            ok(r"/allowed-folders", lambda ids, q, b: self.allowed_folders()),
            ok(r"/launch-presets", lambda ids, q, b: self.launch_presets()),
            ok(r"/prompt-presets", lambda ids, q, b: self.prompt_presets()),
            ok(r"/devices", lambda ids, q, b: self.devices(int_of(q, CALLER))),
            ok(r"/devices/(\d+)", lambda ids, q, b: self.remove_device(int_of(q, CALLER), *ids), "DELETE"),
        ] + (self._agent_routes() + self._subagent_routes() + self._subagent_run_routes() + self._view_routes()
             + self._note_routes() + self._pipeline_routes())

    def route(self, method: str, path: str, query: dict[str, str], body: dict) -> tuple[HTTPStatus, object]:
        if not path.startswith(PREFIX + "/"):
            raise ApiError(HTTPStatus.NOT_FOUND, _("Not found."))
        rest = path[len(PREFIX):].rstrip("/")
        # What the device may (#364): a restricted one only through ccc.api_rights; the admin as before.
        caller = int_of(query, CALLER)
        rights = device_rights.load(self.storage, caller)
        for route_method, pattern, status, handler in self._routes:
            match = pattern.fullmatch(rest)
            if match and route_method == method:
                ids = ids_of(match)
                if ids is None:
                    break
                if rights.admin:
                    return status, handler(ids, query, body)
                cut = api_rights.check(self, rights, caller, method, pattern.pattern, ids, query, body)
                return status, api_rights.cut_down(self, rights, caller, cut, handler(ids, query, body))
        raise ApiError(HTTPStatus.NOT_FOUND, _("Not found."))

    # --- endpoints ------------------------------------------------------------

    def status(self) -> dict:
        queues = [q for q in self.storage.list_queues() if not q.archived]
        return {
            "version": updates.running_version(),
            "language": i18n.language(),
            "daemon_running": daemon_alive(self.storage),
            "conversations": len(queues),
            "running": sum(q.status == QueueStatus.RUNNING for q in queues),
            "needs_approval": len(self.storage.queues_waiting_for_approval()),
            "update": self._update(),
            "restart_needed": updates.restart_needed(self.storage),
        }

    def me(self, caller: int | None) -> dict:
        """The device asking and what it may (#364): the admin everything; a restricted device sees the
        conversations in its folders and those given to it, starts new ones only with can_create."""
        device = self.storage.device_by_id(caller) if caller is not None else None
        return {"device": {"id": device.id, "name": device.name} if device else None,
                **device_rights.describe(device_rights.load(self.storage, caller))}

    def devices(self, caller: int | None) -> dict:
        """The caller's own device: its name, when it was made and last seen, from which address. No device
        learns about the others (Icenux/ccc_android#110): who else is signed in is shown and managed on the
        computer (Settings → Connection and updates → Devices, `ccc api devices`). The list keeps its shape
        (one entry, "current": true; "revoked_at" and "revoked_by" are null) so an older app still finds itself."""
        return {"devices": [
            {"id": d.id, "name": d.name, "created_at": iso(d.created_at), "last_seen_at": iso(d.last_seen_at),
             "last_ip": d.last_ip, "current": True, "revoked_at": None, "revoked_by": None}
            for d in self.storage.list_devices() if caller is None or d.id == caller]}

    def pair(self, body: dict, ip: str) -> dict:
        """A phone that scanned the QR: its code for a device of its own."""
        from ccc import pairing

        name = _device_name(text_of(body, "name")) or _("Phone")
        paired = pairing.redeem(self.storage, text_of(body, "code").strip(), name)
        if paired is None:
            raise ApiError(HTTPStatus.UNAUTHORIZED, _("The pairing code is wrong, used or has run out."))
        device, token = paired
        self.storage.touch_device(device.id, ip)
        return {"token": token, "device_id": device.id, "name": device.name, "version": updates.running_version()}

    def remove_device(self, caller: int | None, device_id: int) -> dict:
        """A device signs itself out; another device is no business of it (it isn't even told one exists)."""
        if caller is not None and device_id != caller or not self.storage.revoke_device(device_id, REVOKED_BY_APP):
            raise ApiError(HTTPStatus.NOT_FOUND, _("No such device."))
        return {"ok": True}

    def _update(self) -> dict | None:
        """A new ccc release on GitHub (ccc.updates), as the daemon
        last found it; None when looking is turned off."""
        if not updates.check_enabled(self.storage):
            return None
        state = updates.load(self.storage)
        reason = updates.refusal(self.storage) if state.available else None
        return {"available": state.available, "behind": state.behind, "remote_head": state.remote_head,
                "commits": state.commits, "version": state.version, "installed": state.installed,
                "notes": state.notes, "error": state.error, "checked_at": state.checked_at,
                "can_apply": state.available and reason is None, "reason": reason,
                # An install started from here: running (no result yet), or why the last one did not make it.
                "installing": state.installing if state.install_running else None,
                "install_error": updates.install_failure(state)}

    def restart(self) -> dict:
        ok, message = updates.restart(self.storage)
        if not ok:
            raise ApiError(HTTPStatus.CONFLICT, message)
        return {"ok": True, "message": message}

    def update_apply(self) -> dict:
        ok, message = updates.apply(self.storage)
        if not ok:
            raise ApiError(HTTPStatus.CONFLICT, message)
        return {"ok": True, "message": message}

    def conversations(self, archived: bool = False) -> list[dict]:
        queues = [q for q in self.storage.list_queues() if q.archived == archived]
        unseen = self.storage.unseen_queue_ids()
        waiting = self.storage.queues_waiting_for_approval()
        # In list order: by group, as in the TUI.
        listed = []
        for group, members in groups.grouped(queues, self.storage.conversation_groups(), groups.mode(self.storage)):
            info = {"key": group.key, "title": group.title} if group is not None else None
            listed += [(q, info) for q in members]
        latest_goals = self.storage.latest_goals()
        # The git state and the goal loop are the list's alone: the app reads neither from one conversation,
        # which it asks for again at every change of the open one.
        return [dict(self._summary(q, q.id in unseen, q.id in waiting, info),
                     git=self._git_of(q), goal=self._goal_of(latest_goals.get(q.id))) for q, info in listed]

    def _summary(self, q, unseen: bool, needs_approval: bool, group: dict | None) -> dict:
        return {
            "id": q.id,
            "name": q.name,
            "path": q.project_path,
            "status": q.status.value,
            "live_busy": q.live_busy,
            "context": self._context_of(q),
            "model": q.context_model,  # as Claude Code's status line named it, null: not reported
            # The Claude account it runs under ("" = the one ccc was started with) and that account's
            # colour (#rrggbb, null: none) — the app shows the name in it, as the TUI does (#362).
            "account": q.profile,
            "account_color": profiles.color_hex(q.profile) or None,
            # #416: the account it is about to move to (null: none asked for), and whether ccc may move it by
            # itself at a usage limit (null: as Settings says — `switch_at_limit` of GET /accounts).
            "switch_to": q.switch_to,
            "switch_account": q.switch_account,
            "delivery_mode": q.delivery_mode.value,
            "archived": q.archived,
            "paused": q.paused,
            "auto_continue": q.auto_continue,
            "pending": self.storage.count_pending_items(q.id),
            "tokens_today": self.storage.queue_token_total(q.id, day=date.today()),
            "needs_approval": needs_approval,
            "unseen": unseen,
            "last_error": q.last_error,
            "next_retry_at": iso(q.next_retry_at),
            "updated_at": iso(q.updated_at),
            "group": group,
        }

    @staticmethod
    def _context_of(q) -> dict | None:
        """How full its context window is, as Claude Code's status line reported it (null: not reported)."""
        if q.context_percent is None:
            return None
        return {"percent": q.context_percent, "tokens": q.context_tokens, "window": q.context_window}

    @staticmethod
    def _goal_of(goal) -> dict | None:
        """Its latest goal loop for the list: while it runs, and for a day after it ended (goals.shown); else null."""
        if not goals.shown(goal):
            return None
        return {"id": goal.id, "status": goal.status.value, "status_label": _(goals.STATUS_LABELS[goal.status]),
                "phase_label": _(goals.PHASE_LABELS[goal.phase]).format(n=goal.round),
                "round": goal.round, "max_rounds": goal.max_rounds, "finished_at": iso(goal.finished_at)}

    def _git_of(self, q) -> dict | None:
        """Its folder's branch and what's uncommitted / ahead / behind — only
        where Claude may run commands anyway (see gitops), and looked up at
        most every GIT_SECONDS per folder (a list asks for every conversation)."""
        from ccc import gitops

        if not gitops.claude_can_run_commands(q):
            return None
        now = time.monotonic()
        with self._lock:
            when, status = self._git.get(q.project_path, (0.0, None))
        if now - when >= GIT_SECONDS:
            status = gitops.work_status(q.project_path)
            with self._lock:
                self._git[q.project_path] = (now, status)
        if status is None:
            return None
        return {"branch": status.branch, "added": status.added, "removed": status.removed,
                "ahead": status.ahead, "behind": status.behind}

    def conversation(self, queue_id: int) -> dict:
        q = self._queue(queue_id)
        own = self.storage.conversation_groups().get(q.id)
        permissions = self.storage.pending_permission_requests(q.id)
        summary = self._summary(
            q, q.id in self.storage.unseen_queue_ids(), bool(permissions),
            {"key": f"own:{own}", "title": own} if own else None,  # its own group (the list adds projects)
        )
        summary.update({
            "session_id": q.session_id,
            "flags": launch_options.describe_flags(q.launch_flags),
            "remote_control_url": q.remote_control_url,
            "queued": [
                self._task(item, sending=item.status == ItemStatus.RUNNING)  # taken by ccc, waiting for Claude Code to be free
                for item in self.storage.list_undelivered_items(q.id)
            ],
            "permissions": [self._permission(r) for r in permissions],
        })
        return summary

    def messages(self, queue_id: int, after: int | None = None, before: int | None = None,
                 limit: int = MESSAGES_LIMIT) -> dict:
        """Transcript events, each with its index: ?after=N the ones after
        N (polling for new ones), ?before=N the ones before (scrolling
        back); at most `limit`, the newest of them."""
        events = self._events(self._queue(queue_id).session_id)
        start = after + 1 if after is not None else 0
        end = before if before is not None else len(events)
        # A negative or too large number is the nearest end (a negative `end` would count from the back).
        end = max(0, min(end, len(events)))
        start = min(max(start, 0), end)
        start = max(start, end - max(1, min(limit, MESSAGES_MAX)))
        return {
            "total": len(events),
            "messages": [
                {
                    "index": i,
                    "kind": e.kind,
                    "text": i18n.retranslate(e.text) if e.kind == "tool_result" else e.text,
                    "time": iso(e.timestamp),
                    "tool_use_id": e.tool_use_id,
                    "detail": e.detail,
                    # Pictures of the event itself (GET …/messages/{index}/images/{n}) and those its text names
                    # (GET …/images/{name}): ccc_android#113.
                    "images": len(e.images),
                    "image_files": images.names_in(e.text) if e.kind == "human" else [],
                }
                for i, e in enumerate(events[start:end], start)
            ],
        }

    def _active(self, queue_id: int) -> None:
        """409 for an archived conversation: restore it first."""
        self._queue(queue_id)
        try:
            self.storage.ensure_not_archived(queue_id)
        except ArchivedConversationError as exc:
            raise ApiError(HTTPStatus.CONFLICT, str(exc)) from exc

    def send(self, queue_id: int, body: dict) -> dict:
        """{"text", "images": [base64, …]}: a message, with images if any (ccc_android#113) — each kept on the
        computer and named in the message by a line "[Image: /path]", which Claude Code reads."""
        self._active(queue_id)
        text = body.get("text", "")
        sent = body.get("images") or []
        if not isinstance(text, str) or not isinstance(sent, list):
            raise ApiError(HTTPStatus.BAD_REQUEST, _("The message is empty."))
        if len(sent) > images.MAX_PER_MESSAGE:
            raise ApiError(HTTPStatus.BAD_REQUEST, _("At most {n} images in one message.").format(n=images.MAX_PER_MESSAGE))
        try:
            pictures = [images.decode(one) for one in sent]  # all checked before any is kept
        except images.ImageRefused as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
        if not text.strip() and not pictures:
            raise ApiError(HTTPStatus.BAD_REQUEST, _("The message is empty."))
        paths = [images.save(queue_id, data) for data in pictures]
        item = send_message(self.storage, queue_id, images.with_images(text, paths))
        return {"id": item.id, "text": item.prompt_text}

    def image(self, queue_id: int, name: str) -> RawBody:
        """One image sent in the conversation, by the name its message gives — never another file."""
        self._queue(queue_id)
        path = images.file_of(queue_id, name)
        if path is None:
            raise ApiError(HTTPStatus.NOT_FOUND, _("No such image."))
        return RawBody(path.read_bytes(), images.TYPES[path.suffix])

    def transcript_image(self, queue_id: int, index: int, number: int) -> RawBody:
        """The number-th picture of a transcript event (GET …/messages gives how many: "images") — one pasted
        in the terminal, a screenshot Claude took and read."""
        import base64
        import binascii

        events = self._events(self._queue(queue_id).session_id)
        pictures = events[index].images if 0 <= index < len(events) else ()
        if not 0 <= number < len(pictures):
            raise ApiError(HTTPStatus.NOT_FOUND, _("No such image."))
        media_type, encoded = pictures[number]
        try:
            data = base64.b64decode(encoded)
        except (binascii.Error, ValueError) as exc:
            raise ApiError(HTTPStatus.NOT_FOUND, _("No such image.")) from exc
        if images.kind_of(data) is None:
            raise ApiError(HTTPStatus.NOT_FOUND, _("No such image."))
        return RawBody(data, images.TYPES[images.kind_of(data)])

    def retry(self, queue_id: int) -> dict:
        self._queue(queue_id)
        return {"retried": self.storage.retry_queue(queue_id)}

    def seen(self, queue_id: int) -> dict:
        self._queue(queue_id)
        self.storage.mark_seen(queue_id)
        return {"ok": True}

    def rename(self, queue_id: int, body: dict) -> dict:
        """{"name"}: the conversation's new name in ccc (as F2 in the TUI)."""
        self._queue(queue_id)
        name = " ".join(text_of(body, "name").split())
        if not name:
            raise ApiError(HTTPStatus.BAD_REQUEST, _("The conversation needs a name."))
        self.storage.rename_queue(queue_id, name[:200])
        return self.conversation(queue_id)

    def switch_account(self, queue_id: int, body: dict) -> dict:
        """{"account"} (a name from GET /accounts, "" the one ccc was started with): move the conversation there
        with its whole history (#416), as A in the TUI. ccc's daemon does it as soon as Claude isn't working in
        it; until then the conversation's `switch_to` says where it goes. 409 while it works or when it can't."""
        from ccc import account_switch

        self._queue(queue_id)
        if "account" not in body:
            raise ApiError(HTTPStatus.BAD_REQUEST, _("Which account? (account)"))
        target = account_of(body["account"])
        try:
            account_switch.request(self.storage, queue_id, target)
        except account_switch.SwitchError as exc:
            raise ApiError(HTTPStatus.CONFLICT, str(exc)) from exc
        return self.conversation(queue_id)

    def archive(self, queue_id: int, body: dict) -> dict:
        """{"archived": true} into the Archive, false back (as x in the TUI)."""
        self._queue(queue_id)
        archived = body.get("archived")
        if not isinstance(archived, bool):
            raise ApiError(HTTPStatus.BAD_REQUEST, _("archived must be true or false."))
        self.storage.set_queue_archived(queue_id, archived)
        return self.conversation(queue_id)

    def delete(self, queue_id: int) -> dict:
        """Out of ccc with its tasks and history; Claude Code's transcript stays."""
        queue = self._queue(queue_id)
        if queue.status == QueueStatus.RUNNING:
            raise ApiError(HTTPStatus.CONFLICT,
                           _("Claude is working on '{name}' right now — wait or pause it first.").format(name=queue.name))
        self.storage.delete_queue(queue_id)
        return {"deleted": queue_id}

    # --- the task queue (t in the TUI) -------------------------------------------

    def tasks(self, queue_id: int) -> dict:
        """The tasks waiting in the conversation, in order, and its switches."""
        queue = self._queue(queue_id)
        return {
            "paused": queue.paused,
            "auto_continue": queue.auto_continue,
            # May ccc move it to another account at a usage limit (#416)? null: as Settings says.
            "switch_account": queue.switch_account,
            "tasks": [self._task(item, by_routine=item.routine_id is not None)
                      for item in self.storage.list_pending_items(queue_id)],
        }

    @staticmethod
    def _task(item, **more) -> dict:
        """A task (a queued message) as every answer shows it, with what that answer adds."""
        return {"id": item.id, "text": item.prompt_text, "not_before": iso(item.not_before), **more}

    def add_task(self, queue_id: int, body: dict) -> dict:
        """{"text", "when"}: when is empty (as soon as possible), HH:MM, YYYY-MM-DD HH:MM or "reset"."""
        self._active(queue_id)
        text = text_of(body, "text").strip()
        if not text:
            raise ApiError(HTTPStatus.BAD_REQUEST, _("The task is empty."))
        item = self.storage.add_queue_item(queue_id, text, not_before=self._when(body, queue_id))
        return self._task(item)

    def edit_task(self, item_id: int, body: dict) -> dict:
        """{"text"} and / or {"when"} of a task that hasn't started."""
        item = self._pending_item(item_id)
        # Both checked before either is written: a bad `when` must not leave the new text behind its 400.
        text = text_of(body, "text").strip() if "text" in body else None
        if text == "":
            raise ApiError(HTTPStatus.BAD_REQUEST, _("The task is empty."))
        when = self._when(body, item.queue_id) if "when" in body else None
        # The storage changes a task only while it waits: the daemon may have taken it since the look above.
        if text is not None and not self.storage.update_item_text(item.id, text):
            raise self._started()
        if "when" in body and not self.storage.update_item_schedule(item.id, when):
            raise self._started()
        return self.tasks(item.queue_id)

    def remove_task(self, item_id: int) -> dict:
        item = self._pending_item(item_id)
        if not self.storage.skip_item(item.id):
            raise self._started()
        return self.tasks(item.queue_id)

    @staticmethod
    def _started() -> ApiError:
        return ApiError(HTTPStatus.CONFLICT, _("This task has already started."))

    def move_task(self, item_id: int, body: dict) -> dict:
        """{"delta": -1} up, 1 down."""
        item = self._pending_item(item_id)
        delta = body.get("delta")
        if delta not in (-1, 1):
            raise ApiError(HTTPStatus.BAD_REQUEST, _("delta must be -1 or 1."))
        self.storage.move_item(item.id, delta)
        return self.tasks(item.queue_id)

    def switches(self, queue_id: int, body: dict) -> dict:
        """{"paused": bool} start no further tasks; {"auto_continue": bool} after a usage limit;
        {"switch_account": bool | null} may ccc move it to another account at a usage limit (#416), null: as
        Settings says."""
        self._queue(queue_id)
        if "switch_account" in body:
            if body["switch_account"] is not None and not isinstance(body["switch_account"], bool):
                raise ApiError(HTTPStatus.BAD_REQUEST, _("{name} must be true, false or null.").format(name="switch_account"))
            self.storage.set_queue_switch_account(queue_id, body["switch_account"])
        for key, setter in (("paused", self.storage.set_queue_paused),
                            ("auto_continue", self.storage.set_queue_auto_continue)):
            if key in body:
                if not isinstance(body[key], bool):
                    raise ApiError(HTTPStatus.BAD_REQUEST, _("{name} must be true or false.").format(name=key))
                setter(queue_id, body[key])
        return self.tasks(queue_id)

    def _pending_item(self, item_id: int):
        item = self.storage.get_item(item_id)
        if item is None:
            raise ApiError(HTTPStatus.NOT_FOUND, _("No such task."))
        if item.status != ItemStatus.PENDING:
            raise self._started()
        return item

    def _when(self, body: dict, queue_id: int) -> datetime | None:
        from ccc.limits import next_reset
        from ccc.schedule import parse_when

        text = text_of(body, "when")
        reset_at = None
        if text.strip().lower() == "reset":
            # The next reset of the account the conversation runs under, by its own limits.
            from ccc.orchestrator import usage_of

            reset_at = next_reset(usage_of(self.storage.find_queue(queue_id)), datetime.now())
        try:
            return parse_when(text, datetime.now(), reset_at=reset_at)
        except ValueError as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from exc

    # --- the overview (the queue detail in the TUI shows the same) ---------------------

    def overview(self, queue_id: int) -> dict:
        """What Claude does now, what changed in the folder, the tokens of the last days, the latest failures."""
        q = self._queue(queue_id)
        events = self._events(q.session_id)
        return overview.build(self.storage, q, events[-1] if events else None).as_dict()

    # --- groups -----------------------------------------------------------------

    def groups(self) -> dict:
        """The grouping mode and your own groups' names."""
        own = sorted(set(self.storage.conversation_groups().values()), key=str.casefold)
        return {"mode": groups.mode(self.storage), "own": own}

    def set_group(self, queue_id: int, body: dict) -> dict:
        """{"name": "…"} into that own group (made if new); null or "" out of it."""
        self._queue(queue_id)
        name = body.get("name")
        if name is not None and not isinstance(name, str):
            raise ApiError(HTTPStatus.BAD_REQUEST, _("name must be text or null."))
        self.storage.set_conversation_group(queue_id, (name or "").strip() or None)
        return self.conversation(queue_id)

    def rename_group(self, body: dict) -> dict:
        old, new = text_of(body, "old").strip(), text_of(body, "new").strip()
        if not old or not new:
            raise ApiError(HTTPStatus.BAD_REQUEST, _("Give the group's name and its new name."))
        groups.rename(self.storage, old, new)
        return self.groups()

    def delete_group(self, body: dict) -> dict:
        name = text_of(body, "name").strip()
        if not name:
            raise ApiError(HTTPStatus.BAD_REQUEST, _("Give the group's name."))
        groups.delete(self.storage, name)
        return self.groups()

    # --- finding and sharing -------------------------------------------------------

    def search(self, text: str) -> list[dict]:
        """Every conversation's messages (archived too), newest first."""
        from ccc.search import search_conversations

        return [
            {"conversation_id": h.queue_id, "name": h.queue_name, "time": iso(h.timestamp), "kind": h.kind,
             "snippet": h.snippet}
            for h in search_conversations(self.storage, text)
        ]

    def export(self, queue_id: int) -> dict:
        """The conversation as Markdown, secrets masked — to share from the phone."""
        from ccc.search import markdown_export

        self._queue(queue_id)
        filename, text = markdown_export(self.storage, queue_id)
        return {"filename": filename, "markdown": text}

    def files(self, queue_id: int, text: str) -> list[str]:
        """Files of the conversation's folder for an @-mention, best first."""
        from ccc import gitops
        from ccc.file_mentions import INDEX, rank

        queue = self._queue(queue_id)
        return rank(INDEX.files(queue.project_path, gitops.claude_can_run_commands(queue)), text)

    def slash_commands(self, queue_id: int) -> dict:
        """The slash commands a message of the conversation can use, as its Claude Code names them in its folder
        (ccc_android#132); `from_claude` false: Claude Code couldn't be asked, the few every version has."""
        from ccc import profiles, slash_commands

        queue = self._queue(queue_id)
        agent = profiles.get(queue.profile)
        if agent is not None and agent.is_command:
            return {"commands": [], "from_claude": False}  # another agent than Claude Code: no slash commands
        # A message typed into an interactive Claude Code (not `claude -p`) has the terminal's commands too.
        terminal = queue.delivery_mode.managed or queue.delivery_mode == DeliveryMode.LIVE_TERMINAL
        listed, from_claude = slash_commands.commands(queue.project_path, queue.profile, terminal)
        return {
            "commands": [{"name": c.name, "description": c.description, "argument_hint": c.argument_hint,
                          "aliases": list(c.aliases)} for c in listed],
            "from_claude": from_claude,
        }

    def waiting(self) -> list[dict]:
        """Conversations that need you, most urgent first (Alt+N in the TUI)."""
        from ccc import attention

        return [
            {"conversation_id": w.queue_id, "name": w.name, "kind": w.kind, "label": _(attention.LABELS[w.kind])}
            for w in attention.waiting(self.storage)
        ]

    def prompt_presets(self) -> list[dict]:
        """The preset prompts (Alt+1 … Alt+9): sent at once, or put into the message box."""
        from ccc.prompt_presets import load_prompt_presets

        return [
            {"number": i, "name": p.name, "text": p.text, "send_now": p.send_now}
            for i, p in enumerate(load_prompt_presets(self.storage), 1)
        ]

    def permissions(self) -> list[dict]:
        names = {q.id: q.name for q in self.storage.list_queues()}
        return [
            dict(self._permission(r), conversation=names.get(r.queue_id))
            for queue_id in sorted(self.storage.queues_waiting_for_approval())
            for r in self.storage.pending_permission_requests(queue_id)
        ]

    @staticmethod
    def _permission(request) -> dict:
        return {
            "id": request.id,
            "conversation_id": request.queue_id,
            "tool": request.tool_name,
            "input": request.input,
            "created_at": iso(request.created_at),
        }

    def decide(self, request_id: int, body: dict) -> dict:
        decision = body.get("decision")
        if decision not in DECISIONS:
            raise ApiError(HTTPStatus.BAD_REQUEST, _("decision must be allow, always or deny."))
        request = self.storage.get_permission_request(request_id)
        if request is None:
            raise ApiError(HTTPStatus.NOT_FOUND, _("No such approval."))
        if request.status != "pending":
            raise ApiError(HTTPStatus.CONFLICT, _("This approval has already been decided."))
        # Decided first (the storage writes only while it still waits), then read back: of two answers at
        # once one wins, and the other must neither report its own nor leave an "always" behind a denial.
        self.storage.decide_permission_request(request.id, allow=decision != "deny")
        decided = self.storage.get_permission_request(request.id)
        if decided is None or decided.status != ("denied" if decision == "deny" else "allowed"):
            raise ApiError(HTTPStatus.CONFLICT, _("This approval has already been decided."))
        if decision == "always":
            self.storage.always_allow_tool(request.queue_id, request.tool_name)
        return {"id": request.id, "decision": decision}

    def usage(self, account: str | None = None) -> dict | None:
        """The usage limits of an account (`account` left out: the default one
        of new conversations, ★), as Anthropic reports them: its plan, every
        limit with whether it applies now, and whether usage credits carry it
        on past them. The windows stay for older apps."""
        from ccc.usage_api import account_plan, get_pro_usage

        name = profiles.default_name() if account is None else account.strip()
        if name and profiles.get(name) is None:
            raise ApiError(HTTPStatus.NOT_FOUND, _("No account '{name}'.").format(name=name))
        usage = get_pro_usage(profile=name) if name else get_pro_usage()
        if usage is None:
            return None

        def window(w) -> dict | None:
            return {"percent": w.utilization_pct, "resets_at": iso(w.resets_at)} if w else None

        return {
            "account": name,
            **account_plan(name),
            "five_hour": window(usage.five_hour),
            "seven_day": window(usage.seven_day),
            "per_model": [
                {"model": m.model, "percent": m.utilization_pct, "resets_at": iso(m.resets_at)}
                for m in usage.per_model
            ],
            "limits": [
                {"kind": x.kind, "percent": x.percent, "resets_at": iso(x.resets_at), "active": x.active,
                 "severity": x.severity, "model": x.model or None}
                for x in usage.limits
            ],
            "credits": usage.credits,
        }

    def projects(self) -> list[str]:
        return self.storage.recent_project_paths()

    def sessions(self, path: str, account: str | None = None) -> list[dict]:
        """Claude Code sessions recorded in a folder, newest first (to resume one) — those of `account`
        (api_common.account_of), as each account keeps its own."""
        from ccc.transcript import list_sessions_for_directory

        profile = account_of(account)
        if not path.strip():
            return []
        folder = api_scope.check_folder(self.storage, path)
        if not os.path.isdir(folder):
            return []
        return [
            {"session_id": s.session_id, "modified": iso(s.modified), "first_prompt": s.first_prompt,
             "messages": s.message_count}
            for s in list_sessions_for_directory(folder, profile=profile)
        ]

    def mcp_servers(self, path: str, account: str | None = None) -> list[str]:
        """Names (never the definitions — they can hold tokens) of the MCP
        servers Claude Code would load in a folder, under `account`."""
        profile = account_of(account)
        return mcp_servers.names(api_scope.check_folder(self.storage, path), profile) if path.strip() else []

    def plugins(self, account: str | None = None) -> dict:
        """Ids of the installed Claude Code plugins and the ones the user has
        switched on (what a conversation inherits unless it picks its own), in `account`'s Claude Code."""
        profile = account_of(account)
        return {"installed": plugins.installed(profile), "enabled": plugins.enabled_by_default(profile)}

    def launch_presets(self) -> dict:
        """The New conversation window's presets and the last choice."""
        from ccc import presets

        def choice(c) -> dict | None:
            if c is None:
                return None
            return {"options": sorted(c.selection), "auto_continue": c.auto_continue,
                    "remote_control": c.remote_control}

        return {
            "last": choice(presets.load_last(self.storage)),
            "presets": [dict(choice(c), name=name) for name, c in presets.list_presets(self.storage).items()],
        }

    def launch_options(self) -> dict:
        return {
            "groups": [
                {
                    "key": group.key,
                    "title": _(group.title) if group.title else "",
                    "exclusive": group.exclusive,
                    "required": group.required,
                    # The title's colour (#rrggbb) as in the New conversation window, null: none (#337).
                    "color": launch_options.GROUP_COLORS.get(group.key),
                    "options": [{"key": o.key, "label": _(o.label)} for o in group.options],
                }
                for group in launch_options.groups()
            ],
            "default": sorted(api_scope.default_selection(self.storage, launch_options.DEFAULT_SELECTION)),
        }

    def accounts(self) -> dict:
        """The Claude accounts a new conversation can run under (#239), as the
        New conversation window lists them: "" first (the account ccc was
        started with), then the added ones; each with its colour (#362).
        `default` is the one preselected (★). Adding an account stays on the
        computer: it needs a login there."""
        from ccc.usage_api import account_plan

        # The plan as the account's login says (pro, max, … and the rate limit tier): Anthropic's, never assumed.
        # statusline: whether its Claude Code reports the context fill to ccc (null: settings unreadable or
        # not Claude Code) — without it a conversation shows no context.
        listed = [{"name": "", "label": "", "kind": profiles.KIND_CLAUDE,
                   "color": profiles.color_hex("") or None, **account_plan(""),
                   "statusline": statusline.is_connected(profiles.default_config_dir())}]
        listed += [{"name": p.name, "label": p.name, "kind": p.kind, "color": profiles.color_hex(p.name) or None,
                    **account_plan(p.name),
                    "statusline": None if p.is_command else statusline.is_connected(p.config_dir)}
                   for p in profiles.list_profiles()]
        from ccc import account_switch

        # switch_at_limit (#416): may ccc move a conversation to another account at a usage limit (each one may
        # say otherwise for itself: its switch_account).
        return {"accounts": listed, "default": profiles.default_name(),
                "switch_at_limit": account_switch.globally_allowed(self.storage)}

    def switch_at_limit(self, body: dict) -> dict:
        """{"on": bool}: may ccc move conversations to another account at a usage limit (Settings → Accounts)."""
        from ccc import account_switch

        account_switch.set_globally_allowed(self.storage, flag_of(body, "on", False))
        return self.accounts()

    def connect_statusline(self, body: dict) -> dict:
        """Connect ccc's status line in an account's Claude Code, as Settings →
        Accounts does: the conversations under it then report how full their
        context is. A status line of the user's own stays (handed over)."""
        account = body.get("account", "")
        if not isinstance(account, str):
            raise ApiError(HTTPStatus.BAD_REQUEST, _("account must be a text."))
        name = account.strip()
        profile = profiles.get(name) if name else None
        if name and profile is None:
            raise ApiError(HTTPStatus.NOT_FOUND, _("No account '{name}'.").format(name=name))
        if profile is not None and profile.is_command:
            raise ApiError(HTTPStatus.BAD_REQUEST, _("This account isn't Claude Code."))
        try:
            statusline.connect(profile.config_dir if profile else profiles.default_config_dir())
        except statusline.SetupError as error:
            raise ApiError(HTTPStatus.CONFLICT, str(error)) from error
        return {"account": name, "statusline": True}

    def allowed_folders(self) -> dict:
        """Where the app may start a conversation (ccc.api_scope): the folders
        and everything inside them. `roots` false = none set on the computer,
        so the folders are those ccc has conversations in."""
        return {"folders": [str(f) for f in api_scope.allowed_folders(self.storage)],
                "roots": bool(api_scope.roots(self.storage))}

    def create(self, body: dict) -> dict:
        """A new conversation, as the New conversation window starts it.
        Options missing from a required group (session, permissions) are
        the defaults."""
        path = body.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ApiError(HTTPStatus.BAD_REQUEST, _("Choose a directory."))
        folder = api_scope.check_folder(self.storage, path.strip())
        selection = self._selection(body.get("options"))
        api_scope.check_selection(self.storage, selection)
        # The account (GET /accounts): left out = the default one, "" = the one ccc was started with.
        account = body.get("account")
        if account is not None and not isinstance(account, str):
            raise ApiError(HTTPStatus.BAD_REQUEST, _("account must be a text."))
        auto_continue, remote_control = flag_of(body, "auto_continue", True), flag_of(body, "remote_control", False)
        interactive, worktree = flag_of(body, "interactive", True), flag_of(body, "worktree", False)
        for name in launch_options.agent_names(selection):
            # Among the agents of the account the conversation will run under: each has its own ~/.claude/agents.
            if agents.find(name, folder, profiles.for_new_conversation(account)) is None:
                raise ApiError(HTTPStatus.BAD_REQUEST, _("There is no agent “{name}” for this folder.").format(name=name))
        try:
            queue = start_conversation(
                self.storage, folder, selection,
                name=text_of(body, "name"), session_id=text_of(body, "session_id") or None, pr=text_of(body, "pr"),
                auto_continue=auto_continue, remote_control=remote_control, interactive=interactive,
                worktree=worktree, profile=account,
            )
        except ValueError as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
        from ccc.presets import LaunchChoice, save_last

        save_last(self.storage, LaunchChoice(selection, auto_continue, remote_control))
        prompt = body.get("prompt")
        if isinstance(prompt, str) and prompt.strip():
            try:
                send_message(self.storage, queue.id, prompt)
            except ArchivedConversationError as exc:  # a resumed session whose conversation is in the Archive
                raise ApiError(HTTPStatus.CONFLICT, str(exc)) from exc
        return self.conversation(queue.id)

    def _selection(self, options) -> frozenset[str]:
        defaults = api_scope.default_selection(self.storage, launch_options.DEFAULT_SELECTION)
        if options is None:
            return defaults
        if not isinstance(options, list) or not all(isinstance(o, str) for o in options):
            raise ApiError(HTTPStatus.BAD_REQUEST, _("options must be a list of option keys."))
        selection = set(options)
        for group in launch_options.GROUPS:
            chosen = selection & {o.key for o in group.options}
            if group.key == "model":
                chosen |= {k for k in selection if launch_options.is_model(k)}
            if group.exclusive and len(chosen) > 1:
                raise ApiError(HTTPStatus.BAD_REQUEST,
                               _("Choose one of: {options}.").format(options=", ".join(sorted(chosen))))
            if group.required and not chosen:
                selection |= {o.key for o in group.options} & defaults
        known = {o.key for g in launch_options.GROUPS for o in g.options}
        unknown = {k for k in selection - known if not (launch_options.is_mcp_server(k) or launch_options.is_plugin(k) or launch_options.is_agent(k)
                                                   or launch_options.is_model(k))}
        if unknown:
            raise ApiError(HTTPStatus.BAD_REQUEST,
                           _("Unknown options: {options}.").format(options=", ".join(sorted(unknown))))
        chosen_agents = launch_options.agent_names(selection)
        if len(chosen_agents) > 1:
            raise ApiError(HTTPStatus.BAD_REQUEST,
                           _("Choose one of: {options}.").format(options=", ".join(f"agent:{n}" for n in chosen_agents)))
        return frozenset(selection)

    # --- changes (the events stream) -----------------------------------------

    def snapshot(self) -> dict[int, tuple]:
        """What the app shows of each conversation; a difference between
        two snapshots is a change to tell it about."""
        unseen = self.storage.unseen_queue_ids()
        # Each conversation's waiting approvals as (how many, the newest id): a second one arriving while the
        # first still waits, or one answered and another asked in between, is a change too.
        waiting: dict[int, tuple[int, int]] = {}
        for request in self.storage.pending_permission_requests_all():  # oldest first
            waiting[request.queue_id] = (waiting.get(request.queue_id, (0, 0))[0] + 1, request.id)
        own = self.storage.conversation_groups()
        latest_goals = self.storage.latest_goals()
        result = {}
        queues = self.storage.list_queues()
        for q in queues:
            # An archived conversation gets no new transcript: no search through every project for it.
            transcript = self._transcript(q.session_id, look_up=not q.archived)
            try:
                size = transcript.path.stat().st_size if transcript.path else 0
            except OSError:
                size = 0
            # Its tasks as shown (which, their text, time and order; the one being sent), not only how many:
            # a task edited, moved or rescheduled on the computer is a change too.
            tasks = tuple((item.id, hash(item.prompt_text), item.not_before, item.status.value)
                          for item in self.storage.list_undelivered_items(q.id))
            goal = latest_goals.get(q.id)
            result[q.id] = (
                q.name, q.status.value, q.archived, q.paused, q.last_error, own.get(q.id),
                tasks, waiting.get(q.id), q.id in unseen, size, q.live_busy,
                q.context_percent, q.context_tokens, q.context_window, q.context_model,
                q.auto_continue, q.next_retry_at,
                # #416: the account it runs under, the one it moves to, may it switch at a limit (the app shows them).
                q.profile, q.switch_to, q.switch_account,
                (goal.id, goal.status.value, goal.phase, goal.round) if goals.shown(goal) else None,
            )
        self._forget_transcripts({q.session_id for q in queues})
        # Not a conversation: a new ccc version (updates) — told to the app as "update".
        state = updates.load(self.storage)
        result[UPDATE_KEY] = (state.version,) if state.available else ()
        result[PIPELINES_KEY] = self._pipelines_state()
        return result

    def _pipelines_state(self) -> tuple:
        """The workflows (on / off) and their latest runs, with the step an unfinished one waits at."""
        runs = self.storage.list_pipeline_runs(limit=20)
        return (tuple((p.name, p.enabled) for p in self.storage.list_pipelines()),
                tuple((r.id, r.status.value,
                       None if r.status in pipelines.FINISHED else pipelines.waiting_node(self.storage, r.id))
                      for r in runs))

    @staticmethod
    def changes(before: dict[int, tuple], after: dict[int, tuple]) -> dict | None:
        changed = sorted(i for i in after if i >= 0 and before.get(i) != after[i])
        removed = sorted(i for i in set(before) - set(after) if i >= 0)
        update = before.get(UPDATE_KEY, ()) != after.get(UPDATE_KEY, ())
        flows = before.get(PIPELINES_KEY, ()) != after.get(PIPELINES_KEY, ())
        if not changed and not removed and not update and not flows:
            return None
        return {"conversations": changed, "removed": removed, **({"update": True} if update else {}),
                **({"pipelines": True} if flows else {})}

    # --- helpers --------------------------------------------------------------

    def _queue(self, queue_id: int):
        queue = self.storage.find_queue(queue_id)
        if queue is None:
            raise ApiError(HTTPStatus.NOT_FOUND, _("No such conversation."))
        return queue

    def _transcript(self, session_id: str, look_up: bool = True) -> _Transcript:
        with self._lock:
            cached = self._transcripts.setdefault(session_id, _Transcript())
            now = time.monotonic()
            due = look_up and cached.path is None and now - cached.looked_up >= TRANSCRIPT_LOOKUP_SECONDS
            if due:
                cached.looked_up = now  # so that nobody else looks meanwhile
        if due:
            # Outside the lock: the search goes through every project's folder, and the lock is what every
            # conversation's messages wait for.
            cached.path = find_transcript_path(session_id)
        return cached

    def _events(self, session_id: str) -> list[TranscriptEvent]:
        cached = self._transcript(session_id)
        with self._lock:
            if cached.path is None:
                return []
            try:
                events, cached.offset = parse_transcript_events(cached.path, since_byte_offset=cached.offset)
            except OSError:
                return list(cached.events)
            cached.events.extend(events)
            result = list(cached.events)
            # The one just read is the newest; of the others only TRANSCRIPTS_KEPT keep their events.
            if session_id in self._transcripts:
                self._transcripts[session_id] = self._transcripts.pop(session_id)
            read = [t for t in self._transcripts.values() if t.offset]
            for old in read[:-TRANSCRIPTS_KEPT]:
                old.events, old.offset = [], 0
            return result

    def _forget_transcripts(self, sessions: set[str]) -> None:
        """Drop what is cached of the conversations that are gone (deleted here or in the TUI)."""
        with self._lock:
            for session_id in set(self._transcripts) - sessions:
                del self._transcripts[session_id]


class _Handler(BaseHTTPRequestHandler):
    api: Api
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_DELETE(self) -> None:
        self._handle("DELETE")

    def _handle(self, method: str) -> None:
        url = urlsplit(self.path)
        # Blank values kept: `?account=` is the account ccc was started with, not "no account given".
        query = {k: v[-1] for k, v in parse_qs(url.query, keep_blank_values=True).items() if k != CALLER}
        # The phone's language (Accept-Language) for this request only; an app that doesn't say gets the
        # language set in the TUI, as before.
        asked = i18n.from_accept_language(self.headers.get("Accept-Language", ""))
        language_token = i18n.use_for_request(asked)
        body: dict = {}
        denied_folder = ""
        self._device = None
        self._body_read = False
        try:
            if method == "GET" and url.path == PREFIX + "/health":  # no token, no database, not audited: only "the process answers"
                self._send(HTTPStatus.OK, {"ok": True})
                return
            i18n.load(self.api.storage)
            if method == "POST" and url.path == PREFIX + "/pair":
                paired = self.api.pair(self._body(), self._client_ip())  # a refusal is logged below, once
                self._audit(method, url.path, HTTPStatus.CREATED, device=self.api.storage.device_by_id(paired["device_id"]))
                self._send(HTTPStatus.CREATED, paired)
                return
            if method == "POST" and url.path.startswith(PREFIX + "/hooks/"):
                status, result = self._webhook(url.path.removeprefix(PREFIX + "/hooks/"), query)
                self._audit(method, url.path, status)
                self._send(status, result)
                return
            if not self._authorized():
                raise ApiError(HTTPStatus.UNAUTHORIZED, _("Missing or wrong API token."))
            if method == "GET" and url.path == PREFIX + "/events":
                self._events()
                return
            query[CALLER] = str(self._device.id)
            body = self._body(url.path) if method == "POST" else {}
            status, result = self.api.route(method, url.path, query, body)
        except api_scope.FolderNotAllowed as exc:
            status, result = exc.status, {"error": exc.message}
            denied_folder = exc.folder
        except ApiError as exc:
            status, result = exc.status, {"error": exc.message}
        except Exception:
            logger.exception("API request %s %s failed", method, url.path)
            status, result = HTTPStatus.INTERNAL_SERVER_ERROR, {"error": _("Something went wrong in ccc.")}
        finally:
            i18n.end_request(language_token)
        self._audit(method, url.path, status, detail=self._detail(method, url.path, body), denied_folder=denied_folder)
        self._send(status, result)

    @staticmethod
    def _detail(method: str, path: str, body: dict) -> str:
        """The one thing worth keeping of a request's body: the folder of a new conversation."""
        folder = body.get("path") if method == "POST" and path in (PREFIX + "/conversations", PREFIX + "/agents") else None
        return folder if isinstance(folder, str) else ""

    def _audit(self, method: str, path: str, status: int, detail: str = "", device=None, denied_folder: str = "") -> None:
        """Log the request (api_audit) and raise the alarm for what is out of the ordinary."""
        device = device or self._device
        ip = self._client_ip()
        if denied_folder:  # the folder is not allowed: say so, and once per folder
            api_audit.record_folder_denied(self.api.storage, device, ip, method, path, denied_folder)
            api_audit.alarm_folder_denied(self.api.storage, device, denied_folder)
            return
        api_audit.record(self.api.storage, device, ip, method, path, status, detail)
        api_audit.alarm_for(self.api.storage, status, method, path, ip, device)

    def _client_ip(self) -> str:
        # A header is whatever was sent: printable and short before it is kept as the device's address,
        # logged, or told to a notification channel.
        return api_audit.clean(client_ip(self.client_address[0], self.headers.get("X-Forwarded-For", "")), 64)

    def _authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        self._token = header.removeprefix("Bearer ").strip() if header.startswith("Bearer ") else ""
        device = authenticate(self.api.storage, self._token)
        if device is None:
            return False
        self._device = device
        seen = device.last_seen_at
        if seen is None or (datetime.now() - seen).total_seconds() > SEEN_SECONDS:
            self.api.storage.touch_device(device.id, self._client_ip())
        return True

    def _declared_length(self) -> int | None:
        """The body's Content-Length; None when it can't be told (not a plain number, or a chunked body)."""
        declared = (self.headers.get("Content-Length") or "0").strip()
        if self.headers.get("Transfer-Encoding") or not (declared.isascii() and declared.isdigit()):
            return None
        return int(declared)

    def _body_left_unread(self) -> bool:
        """A request body that was not read off the connection (a refused request, a body too long or of
        unknown length, one sent with GET / DELETE): the next request on a kept-alive connection would be
        parsed out of it, so the connection has to close with this answer."""
        return not self._body_read and self._declared_length() != 0

    def _webhook(self, name: str, query: dict[str, str]) -> tuple[HTTPStatus, dict]:
        """POST /api/v1/hooks/NAME — a workflow's webhook (#396): no device token, the workflow's own
        (X-CCC-Token or ?token=), checked in ccc.pipeline_events."""
        from ccc import pipeline_events

        length = self._declared_length()
        if length is None or length > pipeline_events.WEBHOOK_BODY_MAX:
            raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE if length else HTTPStatus.BAD_REQUEST,
                           _("Bad request body."))
        raw = self.rfile.read(length) if length else b""
        self._body_read = True
        token = self.headers.get("X-CCC-Token", "") or query.get("token", "")
        try:
            run = pipeline_events.webhook_run(self.api.storage, name, token, raw, dict(self.headers.items()), query)
        except pipeline_events.WebhookRefused as exc:
            return HTTPStatus(exc.status), {"error": exc.message}
        except ValueError as exc:
            return HTTPStatus.BAD_REQUEST, {"error": str(exc)}
        return HTTPStatus.ACCEPTED, {"run": run.id}

    def _body(self, path: str = "") -> dict:
        length = self._declared_length()
        limit = MAX_MESSAGE_BODY if _MESSAGE_PATH.fullmatch(path) else MAX_BODY
        if length is None or length > limit:  # a chunked body was never read either: refused, not taken for empty
            raise ApiError(HTTPStatus.BAD_REQUEST, _("Bad request body."))
        raw = self.rfile.read(length) if length else b"{}"
        self._body_read = True
        try:
            body = json.loads(raw or b"{}")
        except (ValueError, UnicodeDecodeError) as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, _("The body isn't valid JSON.")) from exc
        if not isinstance(body, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, _("The body must be a JSON object."))
        return body

    def _send(self, status: HTTPStatus, result: object) -> None:
        if isinstance(result, RawBody):
            data, kind = result.data, result.content_type
        else:
            data, kind = json.dumps(result, ensure_ascii=False).encode(), "application/json; charset=utf-8"
        self.send_response(status)
        self.send_header("Content-Type", kind)
        if isinstance(result, RawBody):
            self.send_header("Cache-Control", "private, max-age=86400")  # an image's name never changes
        self.send_header("Content-Length", str(len(data)))
        if self._body_left_unread():
            self.send_header("Connection", "close")  # also makes the server close it (close_connection)
        self.end_headers()
        self.wfile.write(data)

    def _events(self) -> None:
        """Server-Sent Events: "changed" whenever a conversation changes
        (status, queued messages, approvals, a new transcript line);
        the app then fetches what it shows."""
        # Once the stream's headers are out nothing else may be written into it: whatever fails from here on
        # (the app gone, a locked database, …) ends the stream — never _handle's JSON error in its middle.
        self.close_connection = True
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.api.storage.mark_streaming(self._device.id, self._client_ip())
            before = self.api.snapshot()
            # A restricted device (#364) hears only of the conversations it sees — read again each time, as
            # its rights may change on the computer while it listens.
            seen = device_rights.visible_ids(self.api.storage, device_rights.load(self.api.storage, self._device.id))
            quiet = 0.0
            touched = time.monotonic()
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                time.sleep(EVENTS_POLL_SECONDS)
                if time.monotonic() - touched >= EVENTS_TOUCH_SECONDS:
                    touched = time.monotonic()
                    self.api.storage.touch_device(self._device.id, self._client_ip())  # alive: not "last seen" yet
                if not token_valid(self.api.storage, self._token):
                    return  # the device was signed out
                after = self.api.snapshot()
                change = self.api.changes(before, after)
                before = after
                now = device_rights.visible_ids(self.api.storage, device_rights.load(self.api.storage, self._device.id))
                if (seen is None) != (now is None):
                    return  # made the admin or restricted meanwhile: the app connects again and reads it all anew
                if now is not None:
                    change = api_rights.event(change, seen, now)
                    seen = now
                if change is not None:
                    self.wfile.write(f"event: changed\ndata: {json.dumps(change)}\n\n".encode())
                    quiet = 0.0
                else:
                    quiet += EVENTS_POLL_SECONDS
                    if quiet < EVENTS_KEEPALIVE_SECONDS:
                        continue
                    self.wfile.write(b": keepalive\n\n")
                    quiet = 0.0
                self.wfile.flush()
        except OSError:
            pass  # the app went away (a broken pipe, a reset or aborted connection, a timeout)
        except Exception:
            logger.exception("the event stream of device %s failed", self._device.id)  # the app connects again

    def log_message(self, format: str, *args) -> None:
        logger.debug("%s " + format, self.address_string(), *args)


def make_server(storage: Storage, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    handler = type("Handler", (_Handler,), {"api": Api(storage)})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


UPGRADE_CHECK_SECONDS = 60.0


def _stop_when_upgraded(server: ThreadingHTTPServer, upgraded: threading.Event,
                        interval: float = UPGRADE_CHECK_SECONDS) -> None:
    """The package was upgraded under the API (pacman / apt restart nothing): stop serving, so that systemd starts
    it again on the new code — the phone would talk to the old one until a reboot otherwise. Only under systemd."""
    while not upgraded.wait(interval):
        try:
            if updates.under_systemd() and updates.upgraded_under_me():
                logger.info("ccc was upgraded to %s — restarting the API", updates.version_on_disk())
                upgraded.set()
                server.shutdown()
        except Exception:
            logger.exception("checking for an upgrade failed")


def serve(db_path: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> bool:
    """Serve until stopped; True when it stopped because ccc was upgraded under it."""
    storage = Storage(db_path)
    i18n.load(storage)
    server = make_server(storage, host, port)
    if not has_token(storage):
        logger.warning("no API token yet — every request is refused until you make one: ccc api token")
    logger.info("ccc API on http://%s:%s%s", host, port, PREFIX)
    upgraded = threading.Event()
    threading.Thread(target=_stop_when_upgraded, args=(server, upgraded), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return upgraded.is_set()
