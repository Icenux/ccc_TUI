import os
import shutil
import socket
import subprocess

import pytest

from ccc import tmux


def _listen(path: str) -> socket.socket:
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    return server


def _legacy_dir() -> str:
    path = os.path.dirname(tmux.legacy_socket_path("x"))
    os.makedirs(path, exist_ok=True)
    return path


def test_binary_is_tmux_unless_set(monkeypatch):
    assert tmux.binary() == "tmux"
    monkeypatch.setenv("CCC_TMUX_BIN", "/opt/ccc/tmux")
    assert tmux.binary() == "/opt/ccc/tmux"
    assert tmux.command("ccc", "ls")[0] == "/opt/ccc/tmux"
    assert tmux.own("detach-client") == ["/opt/ccc/tmux", "detach-client"]


def test_socket_dir_is_ccc_own_not_tmux(monkeypatch):
    monkeypatch.delenv("CCC_TMUX_DIR")
    assert tmux.socket_dir() == f"/tmp/ccc-tmux-{os.getuid()}"
    monkeypatch.setenv("TMUX_TMPDIR", "/elsewhere")  # the user's tmux setting doesn't move ccc's
    assert tmux.socket_dir() == f"/tmp/ccc-tmux-{os.getuid()}"


def test_command_uses_own_socket_and_no_user_config(tmux_dir):
    assert tmux.command("ccc-sessions", "has-session", "-t", "=q1:") == [
        "tmux", "-S", f"{tmux_dir}/ccc-sessions", "-f", tmux.config_path(), "has-session", "-t", "=q1:",
    ]


def test_socket_dir_is_created_private(tmp_path, monkeypatch):
    path = tmp_path / "sockets"
    monkeypatch.setenv("CCC_TMUX_DIR", str(path))
    assert tmux.server("ccc") == ["-S", str(path / "ccc")]
    assert path.is_dir() and (path.stat().st_mode & 0o777) == 0o700
    path.chmod(0o755)
    tmux.server("ccc")
    assert (path.stat().st_mode & 0o777) == 0o700


def test_a_symlinked_socket_dir_is_not_used(tmp_path, monkeypatch):
    (tmp_path / "real").mkdir(mode=0o700)
    (tmp_path / "link").symlink_to(tmp_path / "real")
    monkeypatch.setenv("CCC_TMUX_DIR", str(tmp_path / "link"))
    assert tmux.server("ccc") == ["-L", "ccc"]


def test_a_server_from_before_keeps_being_used(tmux_dir):
    legacy = _listen(os.path.join(_legacy_dir(), "ccc-sessions"))
    try:
        assert tmux.server("ccc-sessions") == ["-L", "ccc-sessions"]
        assert tmux.server("ccc") == ["-S", f"{tmux_dir}/ccc"]  # only the server that runs
        new = _listen(os.path.join(tmux_dir, "ccc-sessions"))
        try:
            assert tmux.server("ccc-sessions") == ["-S", f"{tmux_dir}/ccc-sessions"]
        finally:
            new.close()
    finally:
        legacy.close()


def test_a_stale_socket_from_before_is_ignored(tmux_dir):
    path = os.path.join(_legacy_dir(), "ccc-sessions")
    _listen(path).close()  # the file stays, nobody listens
    assert os.path.exists(path)
    assert tmux.server("ccc-sessions") == ["-S", f"{tmux_dir}/ccc-sessions"]


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_a_real_server_lives_in_ccc_own_directory(tmux_dir):
    name = "ccc-test"
    try:
        started = subprocess.run(tmux.command(name, "new-session", "-d", "-s", "t", "sleep 30"),
                                 capture_output=True, timeout=10)
        assert started.returncode == 0, started.stderr
        assert os.path.exists(os.path.join(tmux_dir, name))
        assert not os.path.exists(tmux.legacy_socket_path(name))
        assert subprocess.run(tmux.command(name, "has-session", "-t", "=t"), timeout=10).returncode == 0
    finally:
        subprocess.run(tmux.command(name, "kill-server"), capture_output=True, timeout=10)


def test_config_is_ccc_own_file_not_dev_null(monkeypatch):
    path = tmux.config_path()
    assert os.path.basename(path) == "tmux.conf" and os.path.isfile(path)
    monkeypatch.setenv("CCC_TMUX_CONF", "/nonexistent/tmux.conf")
    assert tmux.config_path() == os.devnull  # missing file: no configuration, never the user's


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_own_config_sets_mouse_scrollback_clipboard_on_a_fresh_server(tmp_path):
    socket_path = str(tmp_path / "s")
    base = ["tmux", "-S", socket_path, "-f", tmux.config_path()]
    subprocess.run([*base, "new-session", "-d", "-s", "t", "sleep 30"], check=True)
    try:
        def show(*option):
            return subprocess.run([*base, "show-options", *option], capture_output=True, text=True).stdout

        assert show("-gv", "mouse").strip() == "on"
        assert int(show("-gv", "history-limit")) >= 10000
        assert show("-sv", "set-clipboard").strip() == "external"
        assert "*:clipboard" in show("-s", "terminal-features")
        # loading it again into the running server adds nothing
        before = show("-s", "terminal-features")
        subprocess.run([*base, "source-file", tmux.config_path()], check=True)
        assert show("-s", "terminal-features") == before
    finally:
        subprocess.run([*base, "kill-server"], capture_output=True)


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_the_users_tmux_configuration_never_reaches_ccc_servers(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".config" / "tmux").mkdir(parents=True)
    (home / ".tmux.conf").write_text("set -g @from-home yes\nset -g prefix C-a\nset -g mouse off\nset -g base-index 5\n")
    (home / ".config" / "tmux" / "tmux.conf").write_text("set -g @from-xdg yes\nset -g history-limit 123\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("CCC_TMUX_DIR", str(tmp_path / "sockets"))
    monkeypatch.delenv("TMUX", raising=False)

    def run(*args):
        return subprocess.run(tmux.command("t", *args), capture_output=True, text=True)

    assert run("new-session", "-d", "-s", "t", "sleep 30").returncode == 0
    try:
        options = run("show-options", "-g").stdout
        assert "@from-home" not in options and "@from-xdg" not in options
        assert run("show-options", "-gv", "prefix").stdout.strip() == "None"
        assert run("show-options", "-gv", "mouse").stdout.strip() == "on"
        assert run("show-options", "-gv", "base-index").stdout.strip() == "0"
        assert run("show-options", "-gv", "history-limit").stdout.strip() == "50000"
    finally:
        run("kill-server")


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_nothing_of_a_stock_tmux_is_left_in_ccc_servers(tmp_path, monkeypatch):
    monkeypatch.setenv("CCC_TMUX_DIR", str(tmp_path / "sockets"))
    monkeypatch.setenv("SHELL", "/usr/bin/fish")  # a login shell that can't run sh syntax
    monkeypatch.delenv("TMUX", raising=False)

    def run(*args):
        return subprocess.run(tmux.command("t", *args), capture_output=True, text=True)

    started = run("new-session", "-d", "-s", "t", "while true; do sleep 30; done")
    assert started.returncode == 0 and started.stderr == ""  # the whole file loads without an error
    try:
        assert run("show-options", "-gv", "prefix").stdout.strip() == "None"
        assert run("show-options", "-gv", "prefix2").stdout.strip() == "None"
        assert run("list-keys", "-T", "prefix").stdout.strip() == ""
        assert run("show-options", "-gv", "default-shell").stdout.strip() == "/bin/sh"
        assert run("has-session", "-t", "=t").returncode == 0  # the sh loop runs whatever $SHELL is
        tmux.load_config(run)
        root = run("list-keys", "-T", "root").stdout
        assert {line.split()[3] for line in root.splitlines()} == tmux.MOUSE_KEYS
        assert "display-menu" not in root and "MouseDrag1Border" not in root and "Status" not in root
        assert "WheelUpPane" in root and "MouseDrag1Pane" in root  # scrolling and selecting stay
        # loading it again (ccc does, into a running server) changes nothing
        tmux.load_config(run)
        assert run("list-keys", "-T", "root").stdout == root
    finally:
        run("kill-server")
