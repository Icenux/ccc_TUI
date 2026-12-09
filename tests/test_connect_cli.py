"""`ccc connect` (#268): logs in with this computer's sound server forwarded, nothing to set up."""
import argparse
import socket
from pathlib import Path

import pytest

from ccc import connect_cli


@pytest.fixture
def short_dir():
    import shutil
    import tempfile

    path = Path(tempfile.mkdtemp(prefix="ccc-", dir="/tmp"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_the_sound_server_is_forwarded_to_a_socket_of_its_own_and_ccc_opens():
    command = connect_cli.ssh_command("user@host", [], Path("/run/user/1000/pulse/native"), "my pc", 42)
    assert command[:2] == ["ssh", "-t"]
    assert "RemoteForward /tmp/ccc-sound-%r-my_pc-42.sock /run/user/1000/pulse/native" in command
    assert "ExitOnForwardFailure=no" in command
    assert command[-2:] == ["user@host", 'exec "$SHELL" -lc ccc']


def test_ssh_options_go_before_the_server_and_without_sound_no_forward():
    command = connect_cli.ssh_command("host", ["--", "-p", "2222"], None, "pc", 1)
    assert command == ["ssh", "-t", "-p", "2222", "host", 'exec "$SHELL" -lc ccc']


def test_the_local_sound_socket_is_found_where_pulse_and_pipewire_put_it(short_dir):
    (short_dir / "pulse").mkdir()
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(short_dir / "pulse" / "native"))
    try:
        assert connect_cli.local_sound_socket({"XDG_RUNTIME_DIR": str(short_dir)}) == short_dir / "pulse" / "native"
        assert connect_cli.local_sound_socket({"PULSE_SERVER": f"unix:{short_dir}/pulse/native"}) is not None
        assert connect_cli.local_sound_socket({"XDG_RUNTIME_DIR": str(short_dir / "none")}) is None
    finally:
        server.close()


def test_run_replaces_itself_with_ssh(monkeypatch):
    calls = []
    monkeypatch.setattr(connect_cli, "local_sound_socket", lambda: None)
    args = argparse.Namespace(server="host", ssh_args=[])
    assert connect_cli.run(args, execvp=lambda name, argv: calls.append(argv)) == 0
    assert calls[0][0] == "ssh" and calls[0][-2] == "host"
