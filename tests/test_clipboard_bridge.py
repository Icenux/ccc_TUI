import subprocess
import threading

from ccc import clipboard_bridge, tmux


def test_changed_buffer_parses_only_the_notification():
    assert clipboard_bridge.changed_buffer("%paste-buffer-changed buffer3\n") == "buffer3"
    assert clipboard_bridge.changed_buffer("%paste-buffer-deleted buffer3") is None
    assert clipboard_bridge.changed_buffer("%output %1 hello") is None


def test_ccc_own_paste_buffers_never_reach_the_clipboard():
    # paste_and_submit loads queued prompts / presets as "ccc-<id>".
    assert clipboard_bridge.changed_buffer("%paste-buffer-changed ccc-19") is None
    assert clipboard_bridge.changed_buffer("%paste-buffer-changed mybuf") is None
    assert clipboard_bridge.changed_buffer("%paste-buffer-changed buffer12x") is None


def test_forward_loads_into_ccc_with_clipboard(monkeypatch, tmux_dir):
    calls = []

    def run(args, input=None, capture_output=True, timeout=5):
        calls.append((args, input))
        return subprocess.CompletedProcess(args, 0, b"copied text" if "save-buffer" in args else b"", b"")

    monkeypatch.setattr(clipboard_bridge.subprocess, "run", run)
    assert clipboard_bridge.forward("buffer3")
    assert calls[0][0] == ["tmux", "-S", f"{tmux_dir}/ccc-sessions", "-f", tmux.config_path(),
                           "save-buffer", "-b", "buffer3", "-"]
    assert calls[1] == (["tmux", "-S", f"{tmux_dir}/ccc", "-f", tmux.config_path(), "load-buffer", "-w", "-"],
                        b"copied text")


def test_control_client_is_read_only(tmux_dir):
    assert clipboard_bridge.control_command(7) == [
        "tmux", "-S", f"{tmux_dir}/ccc-sessions", "-f", tmux.config_path(), "-C", "attach-session", "-r", "-t", "=q7:",
    ]


def test_listen_forwards_each_new_buffer(monkeypatch):
    stop = threading.Event()
    forwarded = []

    class FakeClient:
        def __init__(self, *a, **k):
            self.stdout = iter(["%begin 1\n", "%paste-buffer-changed buffer1\n", "%output %1 x\n",
                                "%paste-buffer-changed buffer2\n"])

        def kill(self):
            stop.set()

        def wait(self):
            pass

    monkeypatch.setattr(clipboard_bridge.subprocess, "Popen", FakeClient)
    monkeypatch.setattr(clipboard_bridge, "forward", lambda name: forwarded.append(name))
    clipboard_bridge.listen(7, stop)
    assert forwarded == ["buffer1", "buffer2"]


def test_a_hung_tmux_loses_one_copy_not_the_bridge(monkeypatch):
    asked = []

    def run(args, **kwargs):
        asked.append(args)
        raise subprocess.TimeoutExpired(args, 5)

    monkeypatch.setattr(clipboard_bridge.subprocess, "run", run)
    assert clipboard_bridge.read_buffer("buffer1") is None
    assert clipboard_bridge.forward("buffer1") is False
    asked.clear()

    stop = threading.Event()

    class FakeClient:
        def __init__(self, *a, **k):
            self.stdout = iter(["%paste-buffer-changed buffer1\n", "%paste-buffer-changed buffer2\n"])

        def kill(self):
            stop.set()

        def wait(self):
            pass

    monkeypatch.setattr(clipboard_bridge.subprocess, "Popen", FakeClient)
    clipboard_bridge.listen(7, stop)  # the thread's function: it must come back, not die of the first timeout
    assert len(asked) == 2  # the second copy was still tried


def test_stopping_ends_a_client_that_says_nothing(monkeypatch):
    # A quiet session prints no line: the thread waits in the read of the client's output, and only the
    # client's end wakes it. `sleep` stands for a `tmux -C attach` with nothing to say.
    import sys

    started = []
    real_popen = subprocess.Popen

    def popen(command, **kwargs):
        client = real_popen([sys.executable, "-c", "import time; time.sleep(60)"], **kwargs)
        started.append(client)
        return client

    monkeypatch.setattr(clipboard_bridge.subprocess, "Popen", popen)
    monkeypatch.setattr(clipboard_bridge, "RETRY_SECONDS", 0.01)
    stop = clipboard_bridge.Stop()
    thread = threading.Thread(target=clipboard_bridge.listen, args=(7, stop), daemon=True)
    thread.start()
    try:
        for _ in range(500):
            if started:
                break
            threading.Event().wait(0.01)
        assert started
        stop.set()
        thread.join(timeout=10)
        assert not thread.is_alive()
        assert started[0].poll() is not None  # the client is gone too, not left attached
        assert len(started) == 1  # and no other was started after the stop
    finally:
        for client in started:
            if client.poll() is None:
                client.kill()


def test_a_client_started_while_stopping_is_ended_at_once():
    killed = []

    class FakeClient:
        def kill(self):
            killed.append(True)

    stop = clipboard_bridge.Stop()
    stop.set()
    stop.attach(FakeClient())
    assert killed == [True]
