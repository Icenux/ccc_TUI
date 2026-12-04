from unittest.mock import MagicMock, patch

from ccc.live_delivery import deliver_to_live_session
from ccc.session_discovery import DiscoveredSession


def _session(status="idle", state=None, pid=1611743, sid="target-sid"):
    return DiscoveredSession(
        session_id=sid, name="proj", cwd="/home/user/projekty", kind="interactive", status=status, pid=pid, state=state
    )


def test_delivers_when_session_ready():
    text_result = MagicMock(returncode=0, stderr="")
    enter_result = MagicMock(returncode=0, stderr="")
    with (
        patch("ccc.live_delivery.discover_sessions", return_value=[_session()]),
        patch("ccc.live_delivery.find_tmux_pane_for_pid", return_value="1:0.2"),
        patch("subprocess.run", side_effect=[text_result, enter_result]) as mock_run,
    ):
        result = deliver_to_live_session("target-sid", "ahoj")

    assert result.delivered is True
    assert result.error is None
    first_call_args = mock_run.call_args_list[0][0][0]
    assert first_call_args == ["tmux", "send-keys", "-t", "1:0.2", "-l", "--", "ahoj"]
    second_call_args = mock_run.call_args_list[1][0][0]
    assert second_call_args == ["tmux", "send-keys", "-t", "1:0.2", "Enter"]


def test_session_not_found():
    with patch("ccc.live_delivery.discover_sessions", return_value=[]):
        result = deliver_to_live_session("target-sid", "ahoj")
    assert result.delivered is False
    assert "no longer running" in result.error


def test_session_busy_not_delivered():
    with patch("ccc.live_delivery.discover_sessions", return_value=[_session(status="busy")]):
        result = deliver_to_live_session("target-sid", "ahoj")
    assert result.delivered is False
    assert "not ready" in result.error


def test_session_blocked_not_delivered():
    with patch("ccc.live_delivery.discover_sessions", return_value=[_session(state="blocked")]):
        result = deliver_to_live_session("target-sid", "ahoj")
    assert result.delivered is False
    assert "not ready" in result.error


def test_pane_not_found():
    with (
        patch("ccc.live_delivery.discover_sessions", return_value=[_session()]),
        patch("ccc.live_delivery.find_tmux_pane_for_pid", return_value=None),
    ):
        result = deliver_to_live_session("target-sid", "ahoj")
    assert result.delivered is False
    assert "pane" in result.error


def test_send_keys_failure_surfaces_error():
    text_result = MagicMock(returncode=1, stderr="can't find pane")
    with (
        patch("ccc.live_delivery.discover_sessions", return_value=[_session()]),
        patch("ccc.live_delivery.find_tmux_pane_for_pid", return_value="1:0.2"),
        patch("subprocess.run", return_value=text_result),
    ):
        result = deliver_to_live_session("target-sid", "ahoj")
    assert result.delivered is False
    assert "can't find pane" in result.error


def test_a_prompt_that_starts_with_a_dash_reaches_a_real_tmux_pane(tmp_path):
    """`tmux send-keys -l "- item"` fails ("invalid flag"): the text must come after "--"."""
    import shutil
    import subprocess
    import time

    import pytest

    from ccc.live_delivery import _send_keys

    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    # TMUX_TMPDIR is the test's own (conftest): this is a server of its own, not the developer's.
    subprocess.run(["tmux", "-f", "/dev/null", "new-session", "-d", "-s", "t", "-x", "80", "-y", "10", "cat"], check=True)
    try:
        result = _send_keys("t:0.0", "- item one")
        assert result.delivered, result.error
        shown = ""
        for _ in range(50):
            shown = subprocess.run(["tmux", "capture-pane", "-p", "-t", "t:0.0"], capture_output=True, text=True,
                                   check=False).stdout
            if shown.count("- item one") >= 2:  # typed, and echoed by cat after Enter
                break
            time.sleep(0.05)
        assert shown.count("- item one") >= 2
    finally:
        subprocess.run(["tmux", "kill-server"], capture_output=True, check=False)
