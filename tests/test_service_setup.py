"""`ccc setup` (#413): the systemd --user units and the menu entry for any way ccc is installed, taken away again
by `ccc setup --remove`, offered once by a plain `ccc` without them."""
import subprocess
import sys

import pytest

from ccc import cli, service_setup
from ccc.storage import Storage


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("USER", "user")
    monkeypatch.setattr(service_setup, "installed_by_system", lambda: None)
    monkeypatch.setattr(service_setup, "system_units", lambda: False)
    monkeypatch.setattr(service_setup, "commands", lambda: ("/opt/ccc env/bin/ccc", "/opt/ccc env/bin/ccc-daemon"))
    monkeypatch.setattr(service_setup.sys, "prefix", "/opt/ccc-env")
    found = {"tmux": "/usr/bin/tmux", "claude": "/usr/bin/claude", "systemctl": "/usr/bin/systemctl"}
    monkeypatch.setattr(service_setup.shutil, "which", lambda name: found.get(name))
    return tmp_path, found


class Systemd:
    def __init__(self, available=True, linger="yes"):
        self.calls = []
        self.available = available
        self.linger = linger

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        if args[:2] == ["systemctl", "--user"] and args[2] == "show-environment":
            return subprocess.CompletedProcess(args, 0 if self.available else 1, "", "")
        if args[0] == "loginctl":
            return subprocess.CompletedProcess(args, 0, self.linger + "\n", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    def ran(self, *start):
        return [c for c in self.calls if c[:len(start)] == list(start)]


def test_the_units_run_this_installation(home):
    text = service_setup.render("ccc.service", "/opt/ccc env/bin/ccc", "/opt/ccc env/bin/ccc-daemon", "/opt/ccc-env")
    assert 'ExecStart="/opt/ccc env/bin/ccc-daemon"' in text
    assert "RequiresMountsFor=/opt/ccc-env" in text and text.startswith("# Written by `ccc setup`")
    tui = service_setup.render("ccc-tui.service", "/x/100%/ccc", "d", "/opt/with space")
    assert 'ExecStart="/x/100%%/ccc" tui-service' in tui and 'ExecStop="/x/100%%/ccc" tui-service stop' in tui
    assert "RequiresMountsFor" not in tui  # a path with a space can't be one item of its list


def test_setup_writes_the_units_and_the_menu_entry_and_starts_them(home):
    tmp, _found = home
    systemd, said = Systemd(linger="no"), []
    assert service_setup.setup(run=systemd, out=said.append) == 0
    units = tmp / "config" / "systemd" / "user"
    assert sorted(p.name for p in units.iterdir()) == ["ccc-tui.service", "ccc.service"]
    assert 'Exec="/opt/ccc env/bin/ccc"' in (tmp / "data" / "applications" / "ccc.desktop").read_text()
    assert (tmp / "data" / "icons" / "hicolor" / "512x512" / "apps" / "ccc.png").read_bytes()[:4] == b"\x89PNG"
    assert systemd.ran("systemctl", "--user", "daemon-reload")
    assert systemd.ran("systemctl", "--user", "enable") == [
        ["systemctl", "--user", "enable", "--now", "ccc.service", "ccc-tui.service"]]
    assert any("loginctl enable-linger user" in line for line in said)


def test_setup_options(home):
    tmp, _found = home
    systemd = Systemd()
    assert service_setup.setup(tui=False, api=True, start=False, run=systemd, out=lambda _line: None) == 0
    assert systemd.ran("systemctl", "--user", "enable") == [
        ["systemctl", "--user", "enable", "ccc.service", "ccc-api.service"]]
    look = tmp / "look"
    systemd = Systemd()
    assert service_setup.setup(into=look, run=systemd, out=lambda _line: None) == 0
    assert sorted(p.name for p in look.iterdir()) == ["ccc-tui.service", "ccc.service"]
    assert not systemd.ran("systemctl", "--user", "enable")


def test_without_tmux_nothing_is_written(home):
    tmp, found = home
    del found["tmux"]
    said = []
    assert service_setup.setup(run=Systemd(), out=said.append) == 1
    assert said[0].startswith("✖ tmux") and not (tmp / "config").exists()
    assert service_setup.setup(tui=False, run=Systemd(), out=said.append) == 0


def test_without_systemd_the_units_are_only_written(home):
    tmp, _found = home
    systemd, said = Systemd(available=False), []
    assert service_setup.setup(run=systemd, out=said.append) == 0
    assert (tmp / "config" / "systemd" / "user" / "ccc.service").exists()
    assert not systemd.ran("systemctl", "--user", "enable")
    assert any("no systemd --user" in line for line in said)


def test_a_system_package_brings_its_own_units(home, monkeypatch):
    tmp, _found = home
    monkeypatch.setattr(service_setup, "installed_by_system", lambda: "deb")
    said = []
    assert service_setup.setup(run=Systemd(), out=said.append) == 3
    assert "systemctl --user enable --now ccc ccc-tui" in said[0] and not (tmp / "config").exists()
    assert service_setup.remove(run=Systemd(), out=said.append) == 3


def test_remove_takes_away_only_what_setup_or_the_old_install_script_wrote(home):
    tmp, _found = home
    service_setup.setup(api=True, run=Systemd(), out=lambda _line: None)
    units = tmp / "config" / "systemd" / "user"
    (units / "ccc-api.service").write_text("# Template: bin/install.sh fills in /home/user/ccc\n[Service]\n")
    (units / "other.service").write_text("[Service]\nExecStart=/bin/true\n")
    systemd = Systemd()
    assert service_setup.remove(run=systemd, out=lambda _line: None) == 0
    assert sorted(p.name for p in units.iterdir()) == ["other.service"]
    assert systemd.ran("systemctl", "--user", "disable") == [
        ["systemctl", "--user", "disable", "--now", "ccc.service", "ccc-tui.service", "ccc-api.service"]]
    assert not (tmp / "data" / "applications" / "ccc.desktop").exists()
    assert not (tmp / "data" / "icons" / "hicolor" / "16x16" / "apps" / "ccc.png").exists()


def test_a_plain_ccc_offers_the_setup_once(home, monkeypatch):
    tmp, _found = home
    storage = Storage(tmp / "ccc.db")
    asked, ran = [], []
    monkeypatch.setattr(service_setup, "setup", lambda **kw: ran.append(kw) or 0)
    service_setup.offer(storage, ask=lambda q: asked.append(q) or "n", run=Systemd(), out=lambda _line: None)
    service_setup.offer(storage, ask=lambda q: asked.append(q) or "y", run=Systemd(), out=lambda _line: None)
    assert len(asked) == 1 and ran == []
    storage.set_setting(service_setup.OFFERED_KEY, "")
    service_setup.offer(storage, ask=lambda q: "", run=Systemd(), out=lambda _line: None)
    assert len(ran) == 1


def test_no_offer_when_the_services_are_there(home, monkeypatch):
    tmp, _found = home
    storage = Storage(tmp / "ccc.db")
    monkeypatch.setattr(service_setup, "system_units", lambda: True)
    service_setup.offer(storage, ask=lambda q: pytest.fail("asked"), run=Systemd(), out=lambda _line: None)


def test_the_tui_service_runs_the_supervisor_shipped_with_ccc(monkeypatch):
    seen = []
    import os


    monkeypatch.setattr(os, "execve", lambda path, argv, env: seen.append((argv, env)))
    monkeypatch.delenv("CCC_BIN", raising=False)
    cli.tui_service_command("stop")
    argv, env = seen[0]
    assert argv[1].endswith("ccc/ccc-tui-supervise.sh") and argv[2:] == ["stop"]
    assert env["CCC_BIN"].endswith("ccc") and env["CCC_START_DIR"]


def test_the_shipped_files_are_in_the_package():
    from importlib.resources import files

    for name in ("service/ccc.service", "service/ccc-tui.service", "service/ccc-api.service", "service/ccc.desktop",
                 "icons/ccc.svg", "ccc-tui-supervise.sh"):
        assert (files("ccc") / name).is_file(), name
    assert sys.version_info >= (3, 12)
