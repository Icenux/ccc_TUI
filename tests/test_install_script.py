"""bin/install.sh as an update from a checkout runs it (ccc.updates.install_command): the units of an existing
install are written again from this checkout's templates and systemd reads them before anything restarts."""
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from ccc import updates

ROOT = Path(__file__).resolve().parents[1]


def _tool(folder: Path, name: str, body: str) -> None:
    path = folder / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


@pytest.fixture
def checkout(tmp_path):
    """A copy of install.sh in a checkout whose virtualenv installs nothing: its python is this one (by a link, so the
    units point into the copy) running ccc from this repository, its `ccc` runs `ccc setup` with it."""
    ccc = tmp_path / "ccc"
    shutil.copytree(ROOT / "bin", ccc / "bin")
    venv = ccc / ".venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").symlink_to(sys.executable)
    _tool(venv, "pip", "exit 0\n")
    path = f"{ROOT / 'src'}:{sysconfig.get_paths()['purelib']}"
    _tool(venv, "ccc", f'PYTHONPATH="{path}" exec "$(dirname "$0")/python" -m ccc.cli "$@"\n')
    _tool(venv, "ccc-daemon", "exit 0\n")
    return ccc


def _update(checkout, tmp_path, units):
    """Run the install step of an update with systemctl replaced by a recorder; what it was asked, in order."""
    tools, home, calls = tmp_path / "tools", tmp_path / "home", tmp_path / "systemctl.calls"
    tools.mkdir(exist_ok=True)
    _tool(tools, "systemctl", f'echo "$@" >> "{calls}"\n')
    _tool(tools, "loginctl", "echo yes\n")
    _tool(tools, "claude", "exit 0\n")
    _tool(tools, "tmux", "exit 0\n")
    env = {"PATH": f"{tools}:/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "USER": "user",
           "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local" / "share")}
    done = subprocess.run(["bash", "-c", updates.install_command(units, checkout)], env=env, capture_output=True,
                          text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    return calls.read_text().splitlines(), home / ".config" / "systemd" / "user"


def test_an_update_writes_the_units_again_and_reloads_systemd_before_the_restart(checkout, tmp_path):
    """An install made before the daemon's unit said KillMode=process gets it with the update itself: without it
    the restart that ends the update would take the tmux server with the conversations down with the daemon."""
    folder = tmp_path / "home" / ".config" / "systemd" / "user"
    folder.mkdir(parents=True)
    (folder / "ccc.service").write_text("[Service]\nExecStart=/old/ccc-daemon\n")  # as an older ccc wrote it
    calls, units = _update(checkout, tmp_path, ["ccc.service", "ccc-tui.service"])
    unit = (units / "ccc.service").read_text()
    assert "KillMode=process" in unit and f'ExecStart="{checkout}/.venv/bin/ccc-daemon"' in unit
    assert "@" not in unit
    reload, restart = calls.index("--user daemon-reload"), calls.index("--user restart ccc.service")  # the TUI quits by itself (#447)
    assert reload < restart  # the new unit is in force when the daemon is stopped
    assert not any("ccc-tui.service" in call for call in calls if "restart" in call)
    assert not any("--now" in call for call in calls)  # nothing is started by the script itself
    assert not (units / "ccc-api.service").exists()  # only what was installed before

