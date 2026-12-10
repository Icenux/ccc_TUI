"""What the app needs to move a conversation to another account (ccc_android #114, #416): the events stream
tells it, the task queue's switches and the settings carry it."""
import pytest

from ccc import account_switch, api
from ccc.storage import Storage


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "ccc.db"))


def _queue(storage, tmp_path):
    folder = tmp_path / "shop"
    folder.mkdir(exist_ok=True)
    return storage.create_queue("shop", str(folder), "s1")


def test_an_account_change_is_a_change_for_the_events_stream(storage, tmp_path):
    q = _queue(storage, tmp_path)
    endpoint = api.Api(storage)
    before = endpoint.snapshot()
    storage.set_queue_switch_account(q.id, False)
    after = endpoint.snapshot()
    assert endpoint.changes(before, after) == {"conversations": [q.id], "removed": []}
    storage.request_account_switch(q.id, "work")
    moving = endpoint.snapshot()
    assert endpoint.changes(after, moving) == {"conversations": [q.id], "removed": []}
    storage.clear_account_switch(q.id)
    storage.set_queue_profile(q.id, "work")
    assert endpoint.changes(moving, endpoint.snapshot()) == {"conversations": [q.id], "removed": []}


def test_the_task_queue_says_whether_it_may_switch_at_a_limit(storage, tmp_path):
    q = _queue(storage, tmp_path)
    endpoint = api.Api(storage)
    assert endpoint.tasks(q.id)["switch_account"] is None  # as Settings says
    status, shown = endpoint.route("POST", f"/api/v1/conversations/{q.id}/switches", {}, {"switch_account": True})
    assert status == 200 and shown["switch_account"] is True
    shown = endpoint.route("POST", f"/api/v1/conversations/{q.id}/switches", {}, {"switch_account": None})[1]
    assert shown["switch_account"] is None


def test_settings_carry_switching_at_a_limit(storage):
    endpoint = api.Api(storage)
    assert endpoint.settings()["switch_at_limit"] is False
    assert endpoint.change_settings({"switch_at_limit": True})["switch_at_limit"] is True
    assert account_switch.globally_allowed(storage)
    with pytest.raises(api.ApiError) as error:
        endpoint.change_settings({"switch_at_limit": "yes"})
    assert error.value.status == 400
    with pytest.raises(api.ApiError):  # another field refused: nothing of the request is saved
        endpoint.change_settings({"switch_at_limit": False, "groups": "nope"})
    assert account_switch.globally_allowed(storage)
