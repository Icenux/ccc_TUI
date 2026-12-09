"""ccc's MCP server (stdio, JSON-RPC 2.0, no SDK dependency), attached
to the headless conversations that need approvals (orchestrator.permission_tool_flags). Tool:

- `approve`, behind `claude -p --permission-prompt-tool mcp__ccc__approve`
  in headless conversations not started with "Skip all permission
  checks": when Claude wants a tool that needs approval, the request is
  stored in the ccc database and the call blocks — without a time limit —
  until the user allows or denies it in the TUI. The answer is the JSON
  Claude Code expects: {"behavior": "allow", "updatedInput": …} or
  {"behavior": "deny", "message": …}.

Run as `python -m ccc.permission_mcp` with CCC_DB and CCC_QUEUE_ID set.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time

from ccc.i18n import N_, _
from ccc.notify import CAT_ATTENTION, Notifier
from ccc.storage import Storage

SERVER_NAME = "ccc"
TOOL_NAME = "approve"
FALLBACK_PROTOCOL = "2024-11-05"
POLL_SECONDS = 1.0
DENY_MESSAGE = N_("Denied by the user in ccc.")  # English for Claude; the API shows it translated

_TOOL = {
    "name": TOOL_NAME,
    "description": "Asks the ccc user to approve a tool call (used as Claude Code's permission prompt tool).",
    "inputSchema": {
        "type": "object",
        "properties": {
            "tool_name": {"type": "string"},
            "input": {"type": "object"},
            "tool_use_id": {"type": "string"},
        },
        "required": ["tool_name", "input"],
    },
}


def _preview(tool_input: dict) -> str:
    text = json.dumps(tool_input, ensure_ascii=False)
    return text if len(text) <= 200 else text[:200] + "…"


def decide(storage: Storage, queue_id: int, tool_name: str, tool_input: dict,
           poll: float = POLL_SECONDS, notifier=None) -> dict:
    if storage.is_tool_always_allowed(queue_id, tool_name):
        return {"behavior": "allow", "updatedInput": tool_input}
    request = storage.create_permission_request(queue_id, tool_name, tool_input, pid=os.getpid())
    from ccc import ccc_events

    queue = storage.find_queue(queue_id)
    ccc_events.emit(storage, "approval.waiting", {
        **(ccc_events.conversation_data(queue) if queue else {"conversation_id": queue_id}),
        "request_id": request.id, "tool": tool_name, "input": _preview(tool_input)})
    if notifier is not None:
        name = queue.name if queue else _("queue {id}").format(id=queue_id)
        notifier.send_now(
            _("✋ {name} needs you: Claude wants to use {tool} — {preview}\n"
              "Open the conversation in ccc and press p.").format(name=name, tool=tool_name, preview=_preview(tool_input)),
            CAT_ATTENTION,
        )
    while True:
        current = storage.get_permission_request(request.id)
        if current is None:  # conversation deleted meanwhile
            return {"behavior": "deny", "message": "The conversation was deleted in ccc."}
        if current.status == "allowed":
            return {"behavior": "allow", "updatedInput": tool_input}
        if current.status == "denied":
            return {"behavior": "deny", "message": DENY_MESSAGE}
        time.sleep(poll)


MODULE = "ccc.permission_mcp"  # as in the server's command line (orchestrator.ccc_mcp_flags)


def live_server_pids() -> set[int] | None:
    """The pids of the ccc MCP servers running on this machine (by their command line in /proc), or None when
    that can't be told (no /proc): then nothing may be concluded from it."""
    try:
        entries = os.listdir("/proc")
    except OSError:
        return None
    pids = set()
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as fh:
                arguments = fh.read().split(b"\0")
        except OSError:
            continue  # gone meanwhile, or not ours to read
        if MODULE.encode() in arguments:
            pids.add(int(entry))
    return pids


def cancel_orphaned_requests(storage: Storage, queue_id: int | None = None, live_pids=None) -> int:
    """Deny the approval requests nobody waits for any more: `claude -p` (and with it this server) ended —
    the daemon restarted, the run was killed — while its request was still 'pending', and it would sit in the
    TUI and the app for good. A request is left alone while the server that asked may still be alive: the one
    whose pid it carries, or — a request from before pids were recorded — any ccc MCP server at all.
    Returns how many were denied."""
    # The requests first, the processes after: a request made in between has its server in the list.
    requests = storage.pending_permission_request_pids(queue_id)
    if not requests:
        return 0
    alive = (live_pids or live_server_pids)()
    if alive is None:
        return 0
    cancelled = 0
    for request_id, pid in requests:
        if (pid in alive) if pid is not None else bool(alive):
            continue
        storage.decide_permission_request(request_id, allow=False)
        cancelled += 1
    return cancelled


def handle(message: dict, storage: Storage, queue_id: int, notifier=None) -> dict | None:
    """One JSON-RPC message in, the response out (None for notifications)."""
    method = message.get("method")
    msg_id = message.get("id")
    if msg_id is None:
        return None  # notification, e.g. notifications/initialized

    def result(value):
        return {"jsonrpc": "2.0", "id": msg_id, "result": value}

    if method == "initialize":
        version = (message.get("params") or {}).get("protocolVersion") or FALLBACK_PROTOCOL
        return result({
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": "1"},
        })
    if method == "ping":
        return result({})
    if method == "tools/list":
        return result({"tools": [_TOOL]})
    if method == "tools/call":
        params = message.get("params") or {}
        if params.get("name") != TOOL_NAME:
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": "unknown tool"}}
        args = params.get("arguments") or {}
        tool_input = args.get("input") if isinstance(args.get("input"), dict) else {}
        decision = decide(storage, queue_id, str(args.get("tool_name", "?")), tool_input, notifier=notifier)
        return result({"content": [{"type": "text", "text": json.dumps(decision, ensure_ascii=False)}]})
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"unknown method {method}"}}


def main() -> None:
    storage = Storage(os.environ["CCC_DB"])
    queue_id = int(os.environ["CCC_QUEUE_ID"])
    notifier = Notifier(storage)
    write_lock = threading.Lock()

    def respond(message: dict) -> None:
        try:
            response = handle(message, storage, queue_id, notifier)
        except Exception as exc:  # never kill the server over one request
            response = {"jsonrpc": "2.0", "id": message.get("id"),
                        "error": {"code": -32603, "message": type(exc).__name__}}
        if response is not None:
            with write_lock:
                sys.stdout.write(json.dumps(response) + "\n")
                sys.stdout.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if message.get("method") == "tools/call":
            # Blocks until the user decides — keep answering pings meanwhile.
            threading.Thread(target=respond, args=(message,), daemon=True).start()
        else:
            respond(message)


if __name__ == "__main__":
    main()
