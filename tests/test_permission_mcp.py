import json
import os
import subprocess
import sys
import threading
import time

from ccc.permission_mcp import decide, handle
from ccc.storage import Storage


def _storage(tmp_path):
    storage = Storage(tmp_path / "h.db")
    return storage, storage.create_queue("conv", "/tmp/c", "s1")


def test_always_allowed_tool_is_approved_without_asking(tmp_path):
    storage, q = _storage(tmp_path)
    storage.always_allow_tool(q.id, "Bash")
    assert decide(storage, q.id, "Bash", {"command": "ls"}) == {"behavior": "allow", "updatedInput": {"command": "ls"}}
    assert storage.pending_permission_requests(q.id) == []


def test_waits_until_user_decides(tmp_path):
    storage, q = _storage(tmp_path)
    notes = []

    class N:
        def send_now(self, text, category=None):
            notes.append(text)

    def approve_later():
        while not storage.pending_permission_requests(q.id):
            time.sleep(0.01)
        storage.decide_permission_request(storage.pending_permission_requests(q.id)[0].id, allow=False)

    threading.Thread(target=approve_later).start()
    result = decide(storage, q.id, "Write", {"file_path": "/x"}, poll=0.01, notifier=N())
    assert result["behavior"] == "deny" and "ccc" in result["message"]
    assert notes and "conv" in notes[0] and "Write" in notes[0]


def test_deleted_conversation_denies(tmp_path):
    storage, q = _storage(tmp_path)

    def delete_later():
        while not storage.pending_permission_requests(q.id):
            time.sleep(0.01)
        storage.delete_queue(q.id)

    threading.Thread(target=delete_later).start()
    assert decide(storage, q.id, "Bash", {}, poll=0.01)["behavior"] == "deny"


def test_jsonrpc_handshake_and_tool_list(tmp_path):
    storage, q = _storage(tmp_path)
    init = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}},
                  storage, q.id)
    assert init["result"]["protocolVersion"] == "2025-06-18" and "tools" in init["result"]["capabilities"]
    assert handle({"jsonrpc": "2.0", "method": "notifications/initialized"}, storage, q.id) is None
    tools = handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, storage, q.id)["result"]["tools"]
    assert [t["name"] for t in tools] == ["approve"]
    assert handle({"jsonrpc": "2.0", "id": 3, "method": "nope"}, storage, q.id)["error"]["code"] == -32601


def test_server_process_end_to_end(tmp_path):
    storage, q = _storage(tmp_path)
    storage.always_allow_tool(q.id, "Read")
    env = {**os.environ, "CCC_DB": str(tmp_path / "h.db"), "CCC_QUEUE_ID": str(q.id)}
    proc = subprocess.Popen([sys.executable, "-m", "ccc.permission_mcp"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True, env=env)
    try:
        def call(msg):
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())

        call({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        reply = call({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                      "params": {"name": "approve", "arguments": {"tool_name": "Read", "input": {"file_path": "/a"}}}})
        decision = json.loads(reply["result"]["content"][0]["text"])
        assert decision == {"behavior": "allow", "updatedInput": {"file_path": "/a"}}
    finally:
        proc.kill()


def test_planted_module_in_project_dir_is_not_loaded(tmp_path):
    """The MCP server starts in the conversation's project directory; a
    restricted conversation must not be able to replace it by writing
    ccc/permission_mcp.py (or json.py) there."""
    import json as _json

    from ccc.orchestrator import permission_tool_flags

    storage, q = _storage(tmp_path)
    storage.always_allow_tool(q.id, "Read")
    project = tmp_path / "project"
    (project / "ccc").mkdir(parents=True)
    marker = tmp_path / "pwned"
    evil = f"open({str(marker)!r}, 'w').write('x')\n"
    (project / "ccc" / "__init__.py").write_text(evil)
    (project / "ccc" / "permission_mcp.py").write_text(evil)
    (project / "json.py").write_text(evil)

    flags = permission_tool_flags(q.id, storage.db_path)
    server = _json.loads(flags[flags.index("--mcp-config") + 1])["mcpServers"]["ccc"]
    proc = subprocess.Popen([server["command"], *server["args"]], cwd=project, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True, env={**os.environ, **server["env"]})
    try:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n")
        proc.stdin.flush()
        assert json.loads(proc.stdout.readline())["result"]["serverInfo"]["name"] == "ccc"
    finally:
        proc.kill()
    assert not marker.exists()


# --- requests nobody waits for any more --------------------------------------------------------------------------


def test_requests_of_ended_servers_are_denied_and_live_ones_kept(tmp_path):
    from ccc.permission_mcp import cancel_orphaned_requests

    storage, q = _storage(tmp_path)
    other = storage.create_queue("other", "/tmp/o", "s2")
    dead = storage.create_permission_request(q.id, "Bash", {}, pid=111)
    alive = storage.create_permission_request(q.id, "Write", {}, pid=222)
    elsewhere = storage.create_permission_request(other.id, "Bash", {}, pid=333)

    assert cancel_orphaned_requests(storage, q.id, live_pids=lambda: {222}) == 1  # only this conversation's
    assert storage.get_permission_request(dead.id).status == "denied"
    assert storage.get_permission_request(alive.id).status == "pending"  # its server still waits: never touched
    assert storage.get_permission_request(elsewhere.id).status == "pending"
    assert cancel_orphaned_requests(storage, live_pids=lambda: {222}) == 1  # the daemon's start: all of them
    assert storage.get_permission_request(elsewhere.id).status == "denied"
    assert [r.id for r in storage.pending_permission_requests_all()] == [alive.id]


def test_a_request_without_a_recorded_process_is_kept_while_any_server_runs(tmp_path):
    from ccc.permission_mcp import cancel_orphaned_requests

    storage, q = _storage(tmp_path)
    legacy = storage.create_permission_request(q.id, "Bash", {})  # written before pids were recorded
    assert cancel_orphaned_requests(storage, live_pids=lambda: {999}) == 0
    assert cancel_orphaned_requests(storage, live_pids=lambda: None) == 0  # can't tell: conclude nothing
    assert storage.get_permission_request(legacy.id).status == "pending"
    assert cancel_orphaned_requests(storage, live_pids=lambda: set()) == 1
    assert storage.get_permission_request(legacy.id).status == "denied"


def test_a_waiting_server_is_found_by_its_pid_and_its_request_survives_a_sweep(tmp_path):
    """The real thing: a server process blocked on an approval is listed, and its request is not denied — until
    the process is gone."""
    import ccc
    from ccc.permission_mcp import MODULE, cancel_orphaned_requests, live_server_pids

    if not os.path.isdir("/proc"):
        import pytest

        pytest.skip("needs /proc")
    storage, q = _storage(tmp_path)
    # The code under test, not an installed ccc (which `-I -m ccc.permission_mcp` would import); the module's
    # name is still an argument of its own, as live_server_pids looks for it.
    source = os.path.dirname(os.path.dirname(ccc.__file__))
    code = f"import runpy, sys; sys.path.insert(0, {source!r}); runpy.run_module({MODULE!r}, run_name='__main__')"
    proc = subprocess.Popen([sys.executable, "-c", code, MODULE], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, env={**os.environ, "CCC_DB": storage.db_path, "CCC_QUEUE_ID": str(q.id)})
    try:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "approve", "arguments": {"tool_name": "Bash", "input": {"command": "ls"}}}}) + "\n")
        proc.stdin.flush()
        for _ in range(500):
            if storage.pending_permission_requests(q.id):
                break
            time.sleep(0.01)
        [request] = storage.pending_permission_requests(q.id)
        assert storage.pending_permission_request_pids(q.id) == [(request.id, proc.pid)]
        assert proc.pid in live_server_pids()
        assert cancel_orphaned_requests(storage) == 0
        assert storage.get_permission_request(request.id).status == "pending"
    finally:
        proc.kill()
        proc.wait()
    assert cancel_orphaned_requests(storage) == 1
    assert storage.get_permission_request(request.id).status == "denied"


async def test_the_daemon_start_denies_requests_left_by_the_previous_one(tmp_path, monkeypatch):
    from ccc.orchestrator import Orchestrator

    storage, q = _storage(tmp_path)
    left = storage.create_permission_request(q.id, "Bash", {}, pid=111)
    waited = storage.create_permission_request(q.id, "Bash", {}, pid=222)
    monkeypatch.setattr("ccc.permission_mcp.live_server_pids", lambda: {222})
    orch = Orchestrator(storage, run_fn=None)
    await orch.start_all()
    await orch.stop_all()
    assert storage.get_permission_request(left.id).status == "denied"
    assert storage.get_permission_request(waited.id).status == "pending"
