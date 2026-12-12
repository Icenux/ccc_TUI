import subprocess
from pathlib import Path

import pytest

from ccc import daemon, releases, updates
from ccc.models import QueueStatus
from ccc.storage import Storage


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t",
                    "-c", "tag.gpgsign=false", "-c", "commit.gpgsign=false", *args],
                   check=True, capture_output=True)


@pytest.fixture
def repos(tmp_path):
    """origin (bare), the ccc checkout (a clone on main, tagged 0.1.0) and a second clone that pushes."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    ccc = tmp_path / "ccc"
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(origin), str(ccc)], check=True, capture_output=True)
    (ccc / "a.txt").write_text("one\n")
    (ccc / "bin").mkdir()
    (ccc / "bin" / "install.sh").write_text("#!/bin/sh\n")
    git(ccc, "add", "."); git(ccc, "commit", "-qm", "first"); git(ccc, "tag", "0.1.0")
    git(ccc, "push", "-q", "origin", "main", "--tags")
    subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True, capture_output=True)
    return ccc, other


def release_tag(other, tag, name="b.txt", folder=""):
    """The developer pushes a commit and a tag; the release itself is GitHub's."""
    path = other / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(tag)
    git(other, "add", "."); git(other, "commit", "-qm", f"for {tag}"); git(other, "push", "-q", "origin", "main")
    git(other, "tag", tag); git(other, "push", "-q", "origin", tag)


def github(version="0.2.0", notes="Dashboard\n\nFaster start", tag=None):
    """What releases/latest says, as updates.check() gets it."""
    release = releases.Release(version, f"https://x/{version}/ccc.tar.gz", notes, tag or version)
    return lambda: release


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "h.db"))


def test_up_to_date_then_a_newer_release(repos, storage):
    ccc, _other = repos
    assert not updates.check(storage, ccc, github("0.1.0")).available
    state = updates.check(storage, ccc, github("0.2.0"))
    assert state.available and state.version == "0.2.0" and state.installed == "0.1.0" and state.error is None
    assert state.notes_lines() == ["Dashboard", "Faster start"]
    assert updates.load(storage) == state  # kept for the TUI, the API and the phone
    assert (state.behind, state.remote_head, state.commits) == (1, "0.2.0", ["Dashboard", "Faster start"])


def test_a_release_without_the_artifact_or_an_older_one_is_not_an_update(repos, storage):
    ccc, _other = repos
    assert not updates.check(storage, ccc, lambda: None).available
    assert not updates.check(storage, ccc, github("0.0.9")).available


def test_a_ccc_without_a_version_never_asks(tmp_path, storage):
    nowhere = tmp_path / "not-a-checkout"
    nowhere.mkdir()
    assert updates.installed_version(nowhere) == "0.0.0-dev"
    assert not updates.check(storage, nowhere, github("9.9.9")).available


def test_a_stamped_version_wins_over_the_checkouts_tag(repos, monkeypatch):
    ccc, _other = repos
    assert updates.installed_version(ccc) == "0.1.0"
    monkeypatch.setattr(updates, "__version__", "0.1.5")
    assert updates.installed_version(ccc) == "0.1.5"


def test_github_not_reachable_is_an_error_not_a_crash(repos, storage):
    ccc, _other = repos

    def down():
        raise OSError("no route")

    state = updates.check(storage, ccc, down)
    assert state.error == "OSError" and not state.available
    assert updates.load(storage).error == "OSError"


@pytest.fixture
def old_ccc(monkeypatch):
    """The ccc that runs is 0.1.0 (the test process itself has whatever version its checkout says)."""
    monkeypatch.setattr(updates, "running_version", lambda: "0.1.0")


def installer_says(storage, text):
    """What the installer leaves when it ends: its exit code and the version it installed."""
    (Path(storage.db_path).parent / "update.result").write_text(text + "\n")


def test_apply_moves_the_checkout_to_the_tag_and_starts_the_install(repos, storage, old_ccc):
    ccc, other = repos
    release_tag(other, "0.2.0")
    release_tag(other, "0.3.0", "c.txt")  # main has moved on past the release
    spawned = []
    ok, message = updates.apply(storage, ccc, spawn=lambda command, log: spawned.append((command, log)),
                                units=lambda: ["ccc.service", "ccc-tui.service"], latest=github("0.2.0"))
    assert ok and "0.2.0" in message and "restarts" in message
    assert (ccc / "b.txt").exists() and not (ccc / "c.txt").exists()  # the release, not main's head
    command, log = spawned[0]
    # The TUI's service is never restarted (#447): its restart would end the window ccc is shown in.
    assert "--no-start && systemctl --user restart ccc.service )" in command
    assert "--no-tui" not in command and "--api" not in command
    assert log.name == "update.log"
    # Started, not done: nothing says "installed" before the installer has said so.
    state = updates.load(storage)
    assert state.install_running and state.available and state.installed == "0.1.0"
    assert state.notified_version == "0.2.0"  # and no "update available" notice for it meanwhile
    installer_says(storage, "0 0.2.0")
    state = updates.load(storage)
    assert not state.available and state.installed == "0.2.0" and not state.install_running
    assert updates.install_failure(state) is None
    assert not updates.check(storage, ccc, github("0.2.0")).available


def test_an_install_that_fails_is_not_an_update_done(repos, storage, old_ccc):
    """The install script (or the restart after it) failed: the release is still to install, the failure is
    told — also to the phone, in the lines it shows — and Update now runs the install again."""
    ccc, other = repos
    release_tag(other, "0.2.0")
    spawned = []

    def apply():
        return updates.apply(storage, ccc, spawn=lambda command, log: spawned.append(command),
                             units=lambda: ["ccc.service"], latest=github("0.2.0"))

    assert apply()[0]
    installer_says(storage, "1 0.2.0")
    state = updates.load(storage)
    assert state.available and state.version == "0.2.0" and not state.install_running
    assert "0.2.0" in updates.install_failure(state) and "exit code 1" in updates.install_failure(state)
    assert state.commits[0] == updates.install_failure(state) and state.commits[1:] == ["Dashboard", "Faster start"]
    # The checkout is at the release already (it was moved before the script ran) — that is not "up to date".
    state = updates.check(storage, ccc, github("0.2.0"))
    assert state.available and state.installed == "0.1.0" and updates.install_failure(state)
    assert updates.refusal(storage, ccc) is None  # it can be tried again
    ok, message = apply()
    assert ok and len(spawned) == 2, message
    state = updates.load(storage)
    assert state.install_running and updates.install_failure(state) is None  # a new install, no result yet
    installer_says(storage, "0 0.2.0")
    assert not updates.load(storage).available


def test_while_an_install_runs_another_one_is_not_started(repos, storage, old_ccc):
    ccc, other = repos
    release_tag(other, "0.2.0")
    spawned = []
    assert updates.apply(storage, ccc, spawn=lambda *a: spawned.append(a), units=list, latest=github("0.2.0"))[0]
    assert "being installed" in updates.refusal(storage, ccc)
    ok, message = updates.apply(storage, ccc, spawn=lambda *a: spawned.append(a), units=list, latest=github("0.2.0"))
    assert not ok and "being installed" in message and len(spawned) == 1


def test_an_install_that_never_reports_did_not_finish(storage, old_ccc):
    from datetime import datetime, timedelta

    started = datetime.now() - updates.INSTALL_TIMEOUT - timedelta(minutes=1)
    updates.save(storage, updates.UpdateState(checked_at="2026-11-29T10:00:00", installed="0.1.0", version="0.2.0",
                                              tag="0.2.0", installing="0.2.0",
                                              installing_since=started.isoformat(timespec="seconds")))
    state = updates.load(storage)
    assert state.available and not state.install_running
    assert "did not finish" in updates.install_failure(state)
    installer_says(storage, "0 0.1.9")  # the result of some earlier install says nothing about this one
    assert updates.load(storage).available


def test_the_version_that_runs_settles_an_install_whatever_its_result(storage, monkeypatch):
    """Installed by hand after a failure (or the result was lost): the release runs, so nothing is left to do."""
    updates.save(storage, updates.UpdateState(checked_at="2026-11-29T10:00:00", installed="0.1.0", version="0.2.0",
                                              tag="0.2.0", installing="0.2.0", install_error="1"))
    monkeypatch.setattr(updates, "running_version", lambda: "0.2.0")
    state = updates.load(storage)
    assert not state.available and state.installing is None and updates.install_failure(state) is None


@pytest.mark.parametrize("command, code, logged", [("echo done", "0", "done"), ("echo broken; false && echo more", "1", "broken")])
def test_the_installer_leaves_its_exit_code_next_to_the_log(tmp_path, monkeypatch, command, code, logged):
    import time

    monkeypatch.setattr(updates.shutil, "which", lambda name: None)  # no systemd-run: a detached shell
    result, log = tmp_path / "update.result", tmp_path / "update.log"
    updates.spawn_install(updates._reporting(command, result, "0.2.0"), log)
    deadline = time.monotonic() + 10
    while not result.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert result.read_text().split() == [code, "0.2.0"]
    assert log.read_text().strip() == logged  # all of the command's output, not only its last part's


def test_the_phone_is_told_about_a_running_and_a_failed_install(storage, old_ccc, monkeypatch):
    from ccc import api

    monkeypatch.setattr(updates, "is_checkout", lambda *a: False)  # no git: only the install's own state
    updates.save(storage, updates.UpdateState(
        checked_at="2026-11-29T10:00:00", installed="0.1.0", version="0.2.0", tag="0.2.0", notes="Notes",
        installing="0.2.0", installing_since=updates.datetime.now().isoformat(timespec="seconds")))
    update = api.Api(storage).status()["update"]
    assert update["available"] and update["can_apply"] is False and "being installed" in update["reason"]
    installer_says(storage, "2 0.2.0")
    update = api.Api(storage).status()["update"]
    assert update["available"] and update["can_apply"] is True and update["reason"] is None
    assert "exit code 2" in update["commits"][0] and update["commits"][1:] == ["Notes"]


def test_a_tag_with_a_v_is_fetched_by_its_real_name(repos, storage):
    ccc, other = repos
    release_tag(other, "v0.2.0")
    ok, _ = updates.apply(storage, ccc, spawn=lambda *a: None, units=lambda: [], latest=github("0.2.0", tag="v0.2.0"))
    assert ok and (ccc / "b.txt").exists()


def test_a_release_that_isnt_part_of_main_is_not_applied(repos, storage):
    ccc, other = repos
    git(other, "checkout", "-qb", "side")
    (other / "s.txt").write_text("s")
    git(other, "add", "."); git(other, "commit", "-qm", "side"); git(other, "tag", "0.2.0")
    git(other, "push", "-q", "origin", "0.2.0")
    ok, message = updates.apply(storage, ccc, spawn=lambda *a: pytest.fail("not this"), units=lambda: [],
                                latest=github("0.2.0"))
    assert not ok and "fast-forward" in message and not (ccc / "s.txt").exists()


def test_ccc_as_a_package_downloads_the_artifact_and_pip_installs_it(tmp_path, storage, monkeypatch):
    package = tmp_path / "site-packages"
    package.mkdir()
    monkeypatch.setattr(updates, "__version__", "0.1.0")
    spawned, fetched = [], []
    files = {"ccc.tar.gz": b"the release", "ccc.tar.gz.sha256": _sums(("ccc.tar.gz", b"the release"))}
    ok, message = updates.apply(storage, package, spawn=lambda command, log: spawned.append(command),
                                units=lambda: ["ccc.service"], latest=github("0.2.0"),
                                download=_release_files(files, fetched))
    assert ok, message
    assert fetched[0] == "https://x/0.2.0/ccc.tar.gz" and (tmp_path / "update" / "ccc.tar.gz").is_file()
    assert "-m pip install --quiet --upgrade" in spawned[0] and "&& systemctl --user restart ccc.service )" in spawned[0]


def _release_files(files, fetched=None):
    """A download() that serves a release's files by name (no network); a file it doesn't have is a 404."""
    import urllib.error

    def download(url, target):
        name = url.rsplit("/", 1)[1]
        if fetched is not None:
            fetched.append(url)
        if name not in files:
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(files[name])

    return download


def _apply_package(tmp_path, storage, monkeypatch, files, fetched=None):
    package = tmp_path / "site-packages"
    package.mkdir(exist_ok=True)
    monkeypatch.setattr(updates, "__version__", "0.1.0")
    spawned = []
    ok, message = updates.apply(storage, package, spawn=lambda command, log: spawned.append(command),
                                units=lambda: ["ccc.service"], latest=github("0.2.0"),
                                download=_release_files(files, fetched))
    return ok, message, spawned


def _sums(*entries):
    import hashlib

    return "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in entries).encode()


def test_an_artifact_that_matches_its_own_checksum_file_is_installed(tmp_path, storage, monkeypatch):
    """What the release workflow attaches: ccc.tar.gz.sha256 next to the artifact — SHA256SUMS isn't asked for."""
    artifact, fetched = b"the release", []
    files = {"ccc.tar.gz": artifact, "ccc.tar.gz.sha256": _sums(("ccc.tar.gz", artifact))}
    ok, message, spawned = _apply_package(tmp_path, storage, monkeypatch, files, fetched)
    assert ok, message
    assert fetched == ["https://x/0.2.0/ccc.tar.gz", "https://x/0.2.0/ccc.tar.gz.sha256"]  # the same release's
    assert len(spawned) == 1 and "pip install" in spawned[0]


def test_an_artifact_listed_in_the_releases_checksum_list_is_installed(tmp_path, storage, monkeypatch):
    artifact, fetched = b"the release", []
    files = {"ccc.tar.gz": artifact, "SHA256SUMS": _sums(("ccc_all.deb", b"deb"), ("ccc.tar.gz", artifact))}
    ok, message, spawned = _apply_package(tmp_path, storage, monkeypatch, files, fetched)
    assert ok, message
    assert fetched == ["https://x/0.2.0/ccc.tar.gz", "https://x/0.2.0/ccc.tar.gz.sha256",
                       "https://x/0.2.0/SHA256SUMS"]
    assert len(spawned) == 1 and "pip install" in spawned[0]


@pytest.mark.parametrize("listing", ["ccc.tar.gz.sha256", "SHA256SUMS"])
def test_an_artifact_that_does_not_match_its_checksum_is_not_installed(tmp_path, storage, monkeypatch, listing):
    files = {"ccc.tar.gz": b"tampered with", listing: _sums(("ccc.tar.gz", b"the release"))}
    ok, message, spawned = _apply_package(tmp_path, storage, monkeypatch, files)
    assert not ok and "checksum" in message
    assert spawned == []  # nothing was run
    assert not (tmp_path / "update" / "ccc.tar.gz").exists()  # and nothing is left to install by mistake
    assert updates.load(storage).available  # still to do: not marked as installed


def test_the_checksum_list_does_not_overrule_the_artifacts_own_checksum(tmp_path, storage, monkeypatch):
    files = {"ccc.tar.gz": b"tampered with", "ccc.tar.gz.sha256": _sums(("ccc.tar.gz", b"the release")),
             "SHA256SUMS": _sums(("ccc.tar.gz", b"tampered with"))}
    ok, message, spawned = _apply_package(tmp_path, storage, monkeypatch, files)
    assert not ok and "checksum" in message and spawned == []


@pytest.mark.parametrize("files", [
    {"ccc.tar.gz": b"the release"},
    {"ccc.tar.gz": b"the release", "SHA256SUMS": _sums(("ccc_all.deb", b"deb"))},  # the system packages only
    {"ccc.tar.gz": b"the release", "ccc.tar.gz.sha256": b"not a checksum\n"},
])
def test_a_release_without_a_checksum_for_the_artifact_is_not_installed(tmp_path, storage, monkeypatch, files):
    ok, message, spawned = _apply_package(tmp_path, storage, monkeypatch, files)
    assert not ok and "ccc.tar.gz" in message and "checksum" in message and spawned == []
    assert not (tmp_path / "update" / "ccc.tar.gz").exists()
    assert updates.load(storage).available


@pytest.mark.parametrize("listing", ["ccc.tar.gz.sha256", "SHA256SUMS"])
def test_the_checksums_of_an_earlier_update_do_not_vouch_for_this_one(tmp_path, storage, monkeypatch, listing):
    old = tmp_path / "update" / listing
    old.parent.mkdir()
    old.write_bytes(_sums(("ccc.tar.gz", b"the release")))
    ok, _message, spawned = _apply_package(tmp_path, storage, monkeypatch, {"ccc.tar.gz": b"the release"})
    assert not ok and spawned == []


def test_only_the_latest_release_is_ever_installed(tmp_path, storage, monkeypatch):
    """Why a release without a checksum can be refused: apply() asks for the latest release again and installs
    that one — never the address an earlier look saved."""
    updates.save(storage, updates.UpdateState(checked_at="2026-11-29T10:00:00", installed="0.1.0", version="0.1.5",
                                              tag="0.1.5", url="https://x/0.1.5/ccc.tar.gz"))
    fetched = []
    files = {"ccc.tar.gz": b"the release", "ccc.tar.gz.sha256": _sums(("ccc.tar.gz", b"the release"))}
    ok, message, _spawned = _apply_package(tmp_path, storage, monkeypatch, files, fetched)
    assert ok, message
    assert fetched and all(url.startswith("https://x/0.2.0/") for url in fetched)


def test_checksum_lists_are_read_as_sha256sum_writes_them():
    digest = "a" * 64
    text = f"{'b' * 64}  ccc_all.deb\n{digest.upper()} *ccc.tar.gz\nnot a line\nabc  ccc.tar.gz.sig\n"
    assert releases.parse_checksums(text, "ccc.tar.gz") == digest
    assert releases.parse_checksums(text, "other.tar.gz") is None
    assert releases.parse_checksums("short  ccc.tar.gz\n", "ccc.tar.gz") is None
    assert releases.checksums_url("https://github.com/nekdo/proj/releases/download/1.2.3/ccc.tar.gz") == \
        "https://github.com/nekdo/proj/releases/download/1.2.3/SHA256SUMS"
    assert releases.asset_name("https://github.com/nekdo/proj/releases/download/1.2.3/ccc.tar.gz") == "ccc.tar.gz"
    assert releases.checksum_url("https://github.com/nekdo/proj/releases/download/1.2.3/ccc.tar.gz") == \
        "https://github.com/nekdo/proj/releases/download/1.2.3/ccc.tar.gz.sha256"


def test_ccc_from_a_system_package_leaves_the_update_to_apt(tmp_path, storage, monkeypatch):
    package = tmp_path / "usr-lib-ccc"
    (package / "venv").mkdir(parents=True)
    (package / "install-kind").write_text("deb\n")
    monkeypatch.setattr(updates.sys, "prefix", str(package / "venv"))
    monkeypatch.setattr(updates, "__version__", "0.1.0")
    assert updates.installed_by_system() == "deb"
    ok, message = updates.apply(storage, package, spawn=lambda *a: pytest.fail("apt does this"), units=lambda: [],
                                latest=github("0.2.0"), download=lambda *a: pytest.fail("apt does this"))
    assert not ok and "apt upgrade" in message


def test_ccc_from_the_arch_package_leaves_the_update_to_pacman(tmp_path, storage, monkeypatch):
    package = tmp_path / "usr-lib-ccc"
    (package / "venv").mkdir(parents=True)
    (package / "install-kind").write_text("pacman\n")
    monkeypatch.setattr(updates.sys, "prefix", str(package / "venv"))
    monkeypatch.setattr(updates, "__version__", "0.1.0")
    assert updates.installed_by_system() == "pacman"
    ok, message = updates.apply(storage, package, spawn=lambda *a: pytest.fail("pacman does this"), units=lambda: [],
                                latest=github("0.2.0"), download=lambda *a: pytest.fail("pacman does this"))
    assert not ok and "pacman -Syu" in message and "apt" not in message


def test_ccc_from_the_rpm_leaves_the_update_to_dnf_or_zypper(tmp_path, storage, monkeypatch):
    package = tmp_path / "usr-lib-ccc"
    (package / "venv").mkdir(parents=True)
    (package / "install-kind").write_text("rpm\n")
    monkeypatch.setattr(updates.sys, "prefix", str(package / "venv"))
    monkeypatch.setattr(updates, "__version__", "0.1.0")
    ok, message = updates.apply(storage, package, spawn=lambda *a: pytest.fail("dnf does this"), units=lambda: [],
                                latest=github("0.2.0"), download=lambda *a: pytest.fail("dnf does this"))
    assert not ok and "dnf upgrade" in message and "zypper update" in message


def test_a_download_that_fails_changes_nothing(tmp_path, storage, monkeypatch):
    package = tmp_path / "site-packages"
    package.mkdir()
    monkeypatch.setattr(updates, "__version__", "0.1.0")

    def broken(url, target):
        raise OSError("reset")

    ok, message = updates.apply(storage, package, spawn=lambda *a: pytest.fail("nothing to install"),
                                units=lambda: [], latest=github("0.2.0"), download=broken)
    assert not ok and "OSError" in message


@pytest.mark.parametrize("units, expected", [
    (["ccc.service"], "--no-start --no-tui"),
    (["ccc.service", "ccc-tui.service", "ccc-api.service"], "--no-start --api"),
    ([], "--no-systemd"),
])
def test_install_flags_follow_how_it_was_installed(units, expected):
    command = updates.install_command(units, Path("/opt/ccc"))
    assert f"/opt/ccc/bin/install.sh {expected}" in command
    assert ("systemctl" in command) == bool(units)


@pytest.mark.parametrize("prepare, word", [
    (lambda ccc, other, st: git(ccc, "checkout", "-qb", "feature"), "feature"),
    (lambda ccc, other, st: (ccc / "a.txt").write_text("changed\n"), "uncommitted"),
    (lambda ccc, other, st: (((ccc / "x.txt").write_text("x"), git(ccc, "add", "."), git(ccc, "commit", "-qm", "local"))),
     "aren't on"),
    (lambda ccc, other, st: st.update_queue_status(st.create_queue("shop", "/tmp", "s1").id, QueueStatus.RUNNING),
     "shop"),
])
def test_apply_refuses_when_it_isnt_safe_and_changes_nothing(repos, storage, prepare, word):
    ccc, other = repos
    release_tag(other, "0.2.0")
    prepare(ccc, other, storage)
    spawned = []
    ok, message = updates.apply(storage, ccc, spawn=lambda *a: spawned.append(a), units=lambda: [], latest=github("0.2.0"))
    assert not ok and word in message
    assert spawned == [] and not (ccc / "b.txt").exists()  # nothing was moved


def test_apply_when_up_to_date(repos, storage):
    ccc, _other = repos
    ok, message = updates.apply(storage, ccc, spawn=lambda *a: pytest.fail("nothing to install"), units=lambda: [],
                                latest=github("0.1.0"))
    assert not ok and "up to date" in message


class _Notifier:
    def __init__(self):
        self.sent = []

    def send_now(self, text, category=None):
        self.sent.append(text)
        return True


def test_the_daemon_tells_once_per_new_version(repos, storage):
    ccc, _other = repos
    notifier = _Notifier()
    assert daemon.update_tick(storage, notifier, ccc, github("0.1.0")) is None  # nothing new
    text = daemon.update_tick(storage, notifier, ccc, github("0.2.0"))
    assert "0.2.0" in text and "installed: 0.1.0" in text and "Faster start" in text
    assert daemon.update_tick(storage, notifier, ccc, github("0.2.0")) is None  # the same version: not again
    assert daemon.update_tick(storage, notifier, ccc, github("0.3.0")) is not None
    assert len(notifier.sent) == 2


def test_a_notice_that_was_not_sent_is_sent_at_the_next_look(repos, storage):
    ccc, _other = repos

    class Flaky(_Notifier):
        down = True

        def send_now(self, text, category=None):
            return False if self.down else super().send_now(text, category)

    notifier = Flaky()
    assert daemon.update_tick(storage, notifier, ccc, github("0.2.0")) is None  # Telegram was down
    assert updates.load(storage).notified_version != "0.2.0"
    notifier.down = False
    assert "0.2.0" in daemon.update_tick(storage, notifier, ccc, github("0.2.0"))
    assert daemon.update_tick(storage, notifier, ccc, github("0.2.0")) is None  # told once
    assert len(notifier.sent) == 1


def test_the_daemon_tells_a_failed_install_once(repos, storage, monkeypatch):
    from datetime import datetime, timedelta

    ccc, _other = repos
    monkeypatch.setattr(updates, "running_version", lambda: "0.1.0")
    notifier = _Notifier()
    assert daemon.install_failure_tick(storage, notifier) is None  # nothing was installed
    started = datetime.now().isoformat(timespec="seconds")
    updates.save(storage, updates.UpdateState(version="0.2.0", installed="0.1.0", installing="0.2.0",
                                              installing_since=started))
    assert daemon.install_failure_tick(storage, notifier) is None  # still running: nothing to tell yet
    updates._result_path(storage).write_text("1 0.2.0\n")
    text = daemon.install_failure_tick(storage, notifier)
    assert "Installing ccc 0.2.0 failed (exit code 1)" in text
    assert daemon.install_failure_tick(storage, notifier) is None  # told once
    updates.check(storage, ccc, github("0.2.0"))  # the daily look keeps what was told
    assert updates.load(storage).available and updates.install_failure(updates.load(storage))
    assert daemon.install_failure_tick(storage, notifier) is None
    assert notifier.sent == [text]

    # Tried again, and this time the installer never ended: another install, another notice.
    updates._result_path(storage).unlink()
    long_ago = (datetime.now() - updates.INSTALL_TIMEOUT - timedelta(minutes=1)).isoformat(timespec="seconds")
    state = updates.load(storage)
    state.installing_since, state.install_error = long_ago, None
    updates.save(storage, state)
    assert "did not finish" in daemon.install_failure_tick(storage, notifier)
    assert daemon.install_failure_tick(storage, notifier) is None
    assert len(notifier.sent) == 2


def test_a_failure_notice_that_was_not_sent_is_sent_at_the_next_look(storage, monkeypatch):
    monkeypatch.setattr(updates, "running_version", lambda: "0.1.0")

    class Flaky(_Notifier):
        down = True

        def send_now(self, text, category=None):
            return False if self.down else super().send_now(text, category)

    notifier = Flaky()
    updates.save(storage, updates.UpdateState(version="0.2.0", installed="0.1.0", installing="0.2.0",
                                              installing_since="2026-10-30T12:00:00", install_error="2"))
    assert daemon.install_failure_tick(storage, notifier) is None  # Telegram was down
    notifier.down = False
    assert "exit code 2" in daemon.install_failure_tick(storage, notifier)
    assert daemon.install_failure_tick(storage, notifier) is None


def test_a_failed_install_of_a_version_that_runs_now_is_not_told(storage, monkeypatch):
    # Updated another way since (pacman, git pull): nothing is left to do, nothing to say.
    monkeypatch.setattr(updates, "running_version", lambda: "0.2.0")
    updates.save(storage, updates.UpdateState(version="0.2.0", installed="0.1.0", installing="0.2.0",
                                              installing_since="2026-10-30T12:00:00", install_error="2"))
    notifier = _Notifier()
    assert daemon.install_failure_tick(storage, notifier) is None and notifier.sent == []


def test_the_check_can_be_turned_off(repos, storage):
    ccc, _other = repos
    storage.set_setting(updates.CHECK_KEY, "off")
    assert daemon.update_tick(storage, _Notifier(), ccc, github("0.2.0")) is None
    assert not updates.load(storage).available


def test_restart_is_needed_after_an_upgrade_under_a_running_ccc(storage, monkeypatch):
    from ccc import heartbeat

    monkeypatch.setattr(updates, "__version__", "0.1.3")
    monkeypatch.setattr(updates, "version_on_disk", lambda: "0.1.3")
    storage.set_setting(heartbeat.VERSION_KEY, "0.1.3")
    assert not updates.restart_needed(storage)
    monkeypatch.setattr(updates, "version_on_disk", lambda: "0.1.4")  # apt replaced the files
    assert updates.restart_needed(storage)
    monkeypatch.setattr(updates, "__version__", "0.1.4")  # the TUI was restarted, the daemon was not
    assert updates.restart_needed(storage)
    storage.set_setting(heartbeat.VERSION_KEY, "0.1.4")
    assert not updates.restart_needed(storage)


def test_a_checkout_or_a_handmade_build_never_needs_a_restart(storage, monkeypatch):
    monkeypatch.setattr(updates, "__version__", "0.0.0-dev")
    monkeypatch.setattr(updates, "version_on_disk", lambda: "0.0.0-dev")
    assert not updates.restart_needed(storage)
    monkeypatch.setattr(updates, "version_on_disk", lambda: None)
    assert not updates.restart_needed(storage)


def test_version_on_disk_reads_the_installed_file():
    from ccc import __version__

    assert updates.version_on_disk() == __version__


def test_restart_refuses_while_a_task_runs_and_otherwise_restarts_the_units(storage):
    queue = storage.create_queue("shop", "/tmp", "s1")
    storage.update_queue_status(queue.id, QueueStatus.RUNNING)
    ok, message = updates.restart(storage, spawn=lambda *a: pytest.fail("not now"), units=lambda: ["ccc.service"])
    assert not ok and "shop" in message
    storage.update_queue_status(queue.id, QueueStatus.IDLE)
    spawned = []
    ok, _message = updates.restart(storage, spawn=lambda command, log: spawned.append(command),
                                   units=lambda: ["ccc.service", "ccc-tui.service", "ccc-api.service"])
    # Not the TUI's (#447): restarting it ends ccc's tmux session and the terminal you look at ccc in.
    assert ok and spawned == ["systemctl --user restart ccc.service ccc-api.service"]
    ok, message = updates.restart(storage, spawn=lambda *a: pytest.fail("nothing to restart"), units=lambda: [])
    assert not ok and "by hand" in message
    ok, message = updates.restart(storage, spawn=lambda *a: pytest.fail("only the TUI's"), units=lambda: ["ccc-tui.service"])
    assert not ok


def test_restart_also_covers_an_enabled_unit_that_is_not_running(monkeypatch):
    """ccc-api was dead (not started after a reboot) and an update left it dead: enabled counts, too."""
    state = {"ccc.service": {"is-active"}, "ccc-tui.service": {"is-active", "is-enabled"}, "ccc-api.service": {"is-enabled"}}

    def fake_run(cmd, **_):
        verb, unit = cmd[2], cmd[-1]
        return subprocess.CompletedProcess(cmd, 0 if verb in state.get(unit, set()) else 3)

    monkeypatch.setattr(updates.subprocess, "run", fake_run)
    assert updates.running_units() == ["ccc.service", "ccc-tui.service", "ccc-api.service"]
    state["ccc-api.service"] = set()  # neither running nor enabled: left alone
    assert updates.running_units() == ["ccc.service", "ccc-tui.service"]


# --- #348: ccc updated by pacman / apt / git pull, not through its Update window ----------------------------------


def test_an_update_to_the_version_that_runs_now_is_no_update(storage, monkeypatch):
    found = updates.UpdateState(checked_at="2026-11-29T10:00:00", installed="0.2.0", version="0.2.1", tag="0.2.1",
                                url="https://x/0.2.1/ccc.tar.gz", notes="Notes")
    updates.save(storage, found)
    monkeypatch.setattr(updates, "running_version", lambda: "0.2.0")
    assert updates.load(storage).available  # not updated yet: still offered
    monkeypatch.setattr(updates, "running_version", lambda: "0.2.1")  # pacman -Syu, restart
    state = updates.load(storage)
    assert not state.available and (state.tag, state.url, state.notes) == (None, None, "")
    assert state.installed == "0.2.0" and state.checked_at == found.checked_at
    monkeypatch.setattr(updates, "running_version", lambda: "0.2.2")  # and newer than the offer
    assert not updates.load(storage).available
    monkeypatch.setattr(updates, "running_version", lambda: "0.0.0-dev")  # no version: nothing to compare
    assert updates.load(storage).available


def test_the_phone_gets_no_stale_update(storage, monkeypatch):
    from ccc import api

    updates.save(storage, updates.UpdateState(checked_at="2026-11-29T10:00:00", installed="0.2.0", version="0.2.1",
                                              tag="0.2.1", notes="Notes"))
    monkeypatch.setattr(updates, "running_version", lambda: "0.2.1")
    update = api.Api(storage).status()["update"]
    assert update["available"] is False and update["behind"] == 0 and update["version"] is None
    assert update["commits"] == [] and update["can_apply"] is False


def test_after_an_update_the_daemon_looks_again_at_once(storage, monkeypatch):
    from datetime import datetime, timedelta

    now = datetime(2026, 11, 30, 12, 0, 0)
    updates.save(storage, updates.UpdateState(checked_at=(now - timedelta(hours=1)).isoformat(timespec="seconds"),
                                              installed="0.2.0", version="0.2.1", tag="0.2.1"))
    monkeypatch.setattr(updates, "running_version", lambda: "0.2.0")
    assert updates.seconds_until_next_check(storage, now) == 23 * 3600  # the same ccc: the daily rhythm
    monkeypatch.setattr(updates, "running_version", lambda: "0.2.1")
    assert updates.seconds_until_next_check(storage, now) == 0  # updated since the last look


def test_ccc_installed_with_uv_or_pipx_is_updated_by_the_same_tool(tmp_path, storage, monkeypatch):
    """`uv tool install ccc-tui` / `pipx install ccc-tui` (#413): the tool installs the release's version from PyPI."""
    tool = tmp_path / "tool-env"
    tool.mkdir()
    (tool / "uv-receipt.toml").write_text("[tool]\n")
    assert updates.tool_kind(tool) == "uv"
    (tool / "uv-receipt.toml").unlink()
    (tool / "pipx_metadata.json").write_text("{}")
    assert updates.tool_kind(tool) == "pipx" and updates.tool_kind(tmp_path) is None

    monkeypatch.setattr(updates, "__version__", "0.1.0")
    monkeypatch.setattr(updates.sys, "prefix", str(tool))
    monkeypatch.setattr(updates, "_tool", lambda name: f"/opt/bin/{name}")
    spawned = []
    ok, message = updates.apply(storage, tmp_path / "site-packages", spawn=lambda command, log: spawned.append(command),
                                units=lambda: ["ccc.service"], latest=github("0.2.0"),
                                download=lambda url, target: pytest.fail("downloaded"))
    assert ok, message
    assert "/opt/bin/pipx install --force ccc-tui==0.2.0 && systemctl --user restart ccc.service" in spawned[0]
    assert updates.tool_command("uv", "0.2.0", []) == "/opt/bin/uv tool install --force ccc-tui==0.2.0"

    monkeypatch.setattr(updates, "_tool", lambda name: None)
    ok, message = updates.apply(Storage(str(tmp_path / "other.db")), tmp_path / "site-packages",
                                spawn=lambda command, log: spawned.append(command),
                                units=lambda: [], latest=github("0.2.0"), download=lambda url, target: None)
    assert not ok and "pipx" in message and len(spawned) == 1
