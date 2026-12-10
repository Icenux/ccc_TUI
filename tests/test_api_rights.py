"""A device's rights (#364, ccc.device_rights, ccc.api_rights): the admin reaches everything as before; a
restricted device only its conversations, folders and accounts, and none of ccc's own things."""
from http import HTTPStatus

import pytest

from ccc import api, api_rights, api_scope, device_rights
from ccc.api_common import ApiError
from ccc.device_rights import Rights
from ccc.storage import Storage

# Every route a restricted device may NOT use. A route that is neither here nor open (api_rights.rule) fails
# test_every_route_is_sorted: a new route is closed to restricted devices on purpose, never by chance.
CLOSED = {
    ("DELETE", "/agents/(project|user)/([^/]+)"), ("GET", "/agent-options"), ("GET", "/agents"),
    ("GET", "/agents/(project|user)/([^/]+)"), ("POST", "/agents"), ("POST", "/agents/(project|user)/([^/]+)"),
    ("POST", "/agents/prompt"),
    ("GET", "/analytics"), ("POST", "/analytics/archive"),
    ("GET", "/live-sessions"), ("POST", "/live-sessions/([0-9A-Za-z-]+)/prompt"),
    ("GET", "/notes"), ("POST", "/notes"), ("GET", "/notes/item"), ("POST", "/notes/item"),
    ("DELETE", "/notes/item"), ("POST", "/notes/rename"), ("POST", "/notes/archive"),
    ("GET", "/pipelines"), ("GET", "/pipelines/([A-Za-z0-9][A-Za-z0-9._-]{0,63})/runs"),
    ("POST", "/pipelines/([A-Za-z0-9][A-Za-z0-9._-]{0,63})/run"), ("GET", "/pipeline-runs/(\\d+)"),
    ("POST", "/pipeline-runs/(\\d+)/stop"), ("POST", "/pipeline-runs/(\\d+)/answer"),
    ("GET", "/plugins"),
    ("GET", "/routines"), ("POST", "/routines"), ("POST", "/routines/(\\d+)"), ("DELETE", "/routines/(\\d+)"),
    ("POST", "/routines/(\\d+)/enabled"), ("POST", "/routines/(\\d+)/run"),
    ("GET", "/settings"), ("POST", "/settings"), ("POST", "/settings/telegram-test"),
    ("POST", "/settings/telegram-off"), ("POST", "/settings/discord-test"), ("POST", "/settings/discord-off"),
    ("POST", "/prompt-presets"), ("POST", "/launch-presets/delete"),
    ("POST", "/groups/rename"), ("POST", "/groups/delete"),
    ("POST", "/accounts/statusline"), ("POST", "/accounts/switch-at-limit"),
    ("POST", "/update"), ("POST", "/restart"),
}


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "ccc.db"))


@pytest.fixture
def world(storage, tmp_path):
    """Two projects, a conversation in each, a third given by name; a helper restricted to the first."""
    shop, blog, docs = (tmp_path / name for name in ("shop", "blog", "docs"))
    for folder in (shop, blog, docs):
        folder.mkdir()
    api_scope.add_root(storage, str(tmp_path))
    mine = storage.create_queue("shop", str(shop), "s1")
    other = storage.create_queue("blog", str(blog), "s2")
    given = storage.create_queue("docs", str(docs), "s3")
    helper = storage.add_device("helper", "h" * 64)
    admin = storage.add_device("me", "a" * 64)
    device_rights.save(storage, helper.id, Rights(True, (str(shop),), (given.id,), ("",), False))
    return {"api": api.Api(storage), "mine": mine, "other": other, "given": given, "helper": helper.id,
            "admin": admin.id, "shop": shop, "blog": blog}


def call(w, device: str, method: str, where: str, body: dict | None = None, **query):
    query[api.CALLER] = str(w[device])
    return w["api"].route(method, "/api/v1" + where, query, body or {})


def refused(w, device, method, where, body=None, **query) -> int:
    with pytest.raises(ApiError) as error:
        call(w, device, method, where, body, **query)
    return error.value.status


def test_every_route_is_sorted(world):
    unsorted = [(m, p.pattern) for m, p, _s, _h in world["api"]._routes
                if api_rights.rule(m, p.pattern) is None and (m, p.pattern) not in CLOSED]
    assert unsorted == []
    assert not [r for r in CLOSED if api_rights.rule(*r) is not None]  # nothing closed is open as well


def test_a_device_without_rights_is_the_admin(world):
    _status, listed = call(world, "admin", "GET", "/conversations")
    assert {c["id"] for c in listed} == {world["mine"].id, world["other"].id, world["given"].id}
    assert call(world, "admin", "GET", "/me")[1]["admin"] is True
    assert device_rights.load(world["api"].storage, None).admin  # the computer itself


def test_a_restricted_device_sees_its_folders_and_the_conversations_given_to_it(world):
    _status, listed = call(world, "helper", "GET", "/conversations")
    assert {c["id"] for c in listed} == {world["mine"].id, world["given"].id}
    assert call(world, "helper", "GET", f"/conversations/{world['mine'].id}")[0] == HTTPStatus.OK
    other = world["other"].id
    for method, path in (("GET", f"/conversations/{other}"), ("GET", f"/conversations/{other}/messages"),
                         ("POST", f"/conversations/{other}/messages"), ("GET", f"/conversations/{other}/terminal"),
                         ("DELETE", f"/conversations/{other}")):
        assert refused(world, "helper", method, path) == HTTPStatus.NOT_FOUND  # as if it were not there


def test_ccc_s_own_things_are_closed_to_a_restricted_device(world):
    for method, path in (("GET", "/settings"), ("GET", "/pipelines"), ("GET", "/routines"), ("GET", "/analytics"),
                         ("GET", "/notes"), ("GET", "/live-sessions"), ("GET", "/agents"), ("POST", "/update"),
                         ("POST", "/restart"), ("POST", "/groups/rename")):
        assert refused(world, "helper", method, path) == HTTPStatus.FORBIDDEN
    assert refused(world, "helper", "DELETE", f"/devices/{world['admin']}") == HTTPStatus.FORBIDDEN
    assert call(world, "admin", "GET", "/settings")[0] == HTTPStatus.OK


def test_tasks_and_approvals_of_another_conversation_are_not_there(world):
    storage = world["api"].storage
    task = storage.add_queue_item(world["other"].id, "hidden")
    request = storage.create_permission_request(world["other"].id, "Bash", {"command": "ls"})
    mine = storage.create_permission_request(world["mine"].id, "Bash", {"command": "pwd"})
    assert refused(world, "helper", "POST", f"/tasks/{task.id}", {"text": "x"}) == HTTPStatus.NOT_FOUND
    assert refused(world, "helper", "POST", f"/permissions/{request.id}", {"decision": "allow"}) == HTTPStatus.NOT_FOUND
    assert [p["id"] for p in call(world, "helper", "GET", "/permissions")[1]] == [mine.id]
    status = call(world, "helper", "GET", "/status")[1]
    assert (status["conversations"], status["needs_approval"], status["update"]) == (2, 1, None)


def test_starting_a_conversation_needs_the_right_a_folder_and_an_account_of_its_own(world):
    storage, helper = world["api"].storage, world["helper"]
    body = {"path": str(world["shop"]), "account": ""}
    assert refused(world, "helper", "POST", "/conversations", body) == HTTPStatus.FORBIDDEN  # may not create
    device_rights.save(storage, helper, Rights(True, (str(world["shop"]),), (), ("",), True))
    rights = device_rights.load(storage, helper)
    api_rights.check(world["api"], rights, helper, "POST", "/conversations", [], {}, body)  # let through
    with pytest.raises(api_scope.FolderNotAllowed):
        api_rights.check(world["api"], rights, helper, "POST", "/conversations", [], {},
                         {"path": str(world["blog"]), "account": ""})
    for refused_body in ({"path": str(world["shop"]), "account": "work"},
                         {"path": str(world["shop"]), "account": "", "options": ["perm_skip"]}):
        with pytest.raises(ApiError) as error:
            api_rights.check(world["api"], rights, helper, "POST", "/conversations", [], {}, refused_body)
        assert error.value.status == HTTPStatus.FORBIDDEN


def test_moving_a_conversation_only_to_an_account_of_its_own(world):
    assert refused(world, "helper", "POST", f"/conversations/{world['mine'].id}/account",
                   {"account": "work"}) == HTTPStatus.FORBIDDEN


def test_lists_show_only_its_own(world):
    storage = world["api"].storage
    storage.set_conversation_group(world["other"].id, "secret")
    storage.set_conversation_group(world["mine"].id, "work")
    assert call(world, "helper", "GET", "/groups")[1]["own"] == ["work"]
    assert [d["id"] for d in call(world, "helper", "GET", "/devices")[1]["devices"]] == [world["helper"]]
    folders = call(world, "helper", "GET", "/allowed-folders")[1]["folders"]
    assert folders == [str(api_scope.real(world["shop"]))]
    assert all(device_rights.sees_path(device_rights.load(storage, world["helper"]), p)
               for p in call(world, "helper", "GET", "/projects")[1])
    assert [a["name"] for a in call(world, "helper", "GET", "/accounts")[1]["accounts"]] == [""]
    assert refused(world, "helper", "GET", "/sessions", path=str(world["blog"])) == HTTPStatus.FORBIDDEN


def test_me_tells_the_app_what_it_may(world):
    me = call(world, "helper", "GET", "/me")[1]
    assert me["device"]["name"] == "helper"
    assert (me["admin"], me["can_create"], me["accounts"]) == (False, False, [""])
    assert me["conversations"] == [world["given"].id]


def test_the_events_stream_tells_only_of_its_conversations():
    assert api_rights.event({"conversations": [1, 2], "removed": [3, 4]}, {1, 3}, {1}) == \
        {"conversations": [1], "removed": [3]}
    assert api_rights.event({"conversations": [2], "removed": []}, {1}, {1}) is None  # not its own
    assert api_rights.event(None, {1, 5}, {1, 6}) == {"conversations": [6], "removed": [5]}  # rights changed
    assert api_rights.event({"conversations": [], "removed": [], "update": True, "pipelines": True}, {1}, {1}) is None


def test_rights_are_kept_and_the_admin_s_are_none(storage, tmp_path):
    device = storage.add_device("helper", "h" * 64)
    device_rights.save(storage, device.id, Rights(True, (str(tmp_path),), (3, 3), ("", "work"), True))
    assert device_rights.load(storage, device.id) == Rights(True, (str(api_scope.real(tmp_path)),), (3,),
                                                            ("", "work"), True)
    device_rights.save(storage, device.id, device_rights.ADMIN)
    assert storage.device_rights(device.id) is None


def _cli(storage, *argv) -> int:
    import argparse

    from ccc import api_cli

    parser = argparse.ArgumentParser()
    api_cli.add_parser(parser.add_subparsers(dest="command"))
    return api_cli.run(storage, "", parser.parse_args(["api", *argv]))


def test_rights_are_set_on_the_computer(world, capsys):
    storage, helper = world["api"].storage, world["helper"]
    assert _cli(storage, "rights", str(helper), "--add-folder", str(world["blog"]), "--remove-account", "",
                "--add-account", "work", "--create", "on") == 0
    rights = device_rights.load(storage, helper)
    assert set(rights.folders) == {str(api_scope.real(world["shop"])), str(api_scope.real(world["blog"]))}
    assert (rights.accounts, rights.can_create) == (("work",), True)
    assert "restricted" in capsys.readouterr().out
    assert _cli(storage, "rights", str(helper), "--add-conversation", "999") == 1  # no such conversation
    assert _cli(storage, "rights", str(world["admin"]), "--add-folder", str(world["shop"])) == 0  # restricts it
    assert device_rights.load(storage, world["admin"]).restricted
    assert _cli(storage, "rights", str(world["admin"]), "--admin") == 0
    assert storage.device_rights(world["admin"]) is None
