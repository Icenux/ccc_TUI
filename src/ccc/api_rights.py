"""The API's door for a restricted device (ccc.device_rights, #364). Api.route asks it before and after each
request of such a device:

* only the routes listed here are open to it — anything else is 403, so a route added later stays closed to
  restricted devices until it is put here on purpose (tests/test_api_rights.py checks every route is sorted);
* each open route checks what it is given: a conversation it sees (else 404, as if there were none), a folder
  and an account of its own, its own device;
* lists are cut down to what it sees.

The admin (a device without rights set) never comes here."""
from __future__ import annotations

from http import HTTPStatus
from typing import Callable

from ccc import api_scope, device_rights
from ccc.api_common import ApiError
from ccc.device_rights import Rights
from ccc.i18n import _

CONVERSATION = "/conversations/(\\d+)"  # every route of one conversation starts so


def forbidden() -> ApiError:
    return ApiError(HTTPStatus.FORBIDDEN, _("This device may not do that. What it may is set on the computer "
                                            "(Settings → Connection and updates → Devices → Rights)."))


def _no_conversation() -> ApiError:
    return ApiError(HTTPStatus.NOT_FOUND, _("No such conversation."))


# --- checks: (api, rights, caller, ids, query, body) → None or raise -------------------------------------

def _conversation(api, rights: Rights, caller, ids, query, body) -> None:
    queue = api.storage.find_queue(ids[0])
    if queue is None or not device_rights.sees(rights, queue):
        raise _no_conversation()


def _queue_of(api, rights: Rights, queue_id: int | None) -> None:
    queue = api.storage.find_queue(queue_id) if queue_id is not None else None
    if queue is None or not device_rights.sees(rights, queue):
        raise _no_conversation()


def _task(api, rights, caller, ids, query, body) -> None:
    item = api.storage.get_item(ids[0])
    if item is None:
        raise ApiError(HTTPStatus.NOT_FOUND, _("No such task."))
    _queue_of(api, rights, item.queue_id)


def _approval(api, rights, caller, ids, query, body) -> None:
    request = api.storage.get_permission_request(ids[0])
    if request is None:
        raise ApiError(HTTPStatus.NOT_FOUND, _("No such approval."))
    _queue_of(api, rights, request.queue_id)


def _review(api, rights, caller, ids, query, body) -> None:
    review = api.storage.find_review(ids[0])
    if review is None:
        raise ApiError(HTTPStatus.NOT_FOUND, _("No such review."))
    _queue_of(api, rights, review.queue_id)


def _account_given(rights: Rights, account) -> None:
    if account is not None and not isinstance(account, str):
        return  # the endpoint answers 400 for it
    if not device_rights.may_use_account(rights, account):
        raise ApiError(HTTPStatus.FORBIDDEN, _("This device may not use this account."))


def _folder_given(rights: Rights, path: str) -> None:
    if path.strip() and not device_rights.sees_path(rights, path.strip()):
        raise api_scope.FolderNotAllowed(str(api_scope.real(path.strip())))


def _account_query(api, rights, caller, ids, query, body) -> None:
    _account_given(rights, query.get("account"))


def _folder_and_account(api, rights, caller, ids, query, body) -> None:
    _folder_given(rights, query.get("path", ""))
    _account_given(rights, query.get("account"))


def _create(api, rights: Rights, caller, ids, query, body) -> None:
    if not rights.can_create:
        raise forbidden()
    path = body.get("path")
    if isinstance(path, str):
        _folder_given(rights, path)
    _account_given(rights, body.get("account"))
    if api_scope.SKIP_OPTION in api._selection(body.get("options")):
        raise ApiError(HTTPStatus.FORBIDDEN, _("This device may not start a conversation that skips every "
                                               "permission check."))


def _move(api, rights, caller, ids, query, body) -> None:
    _conversation(api, rights, caller, ids, query, body)
    account = body.get("account")
    if isinstance(account, str):
        _account_given(rights, account)


def _own_device(api, rights, caller, ids, query, body) -> None:
    if ids[0] != caller:
        raise forbidden()


def _open(*_args) -> None:
    pass


# --- filters: (api, rights, caller, result) → result -------------------------------------------------------

def _by_id(key: str) -> Callable:
    def cut(api, rights, caller, result):
        seen = device_rights.visible_ids(api.storage, rights)
        return [entry for entry in result if entry.get(key) in seen]
    return cut


def _status(api, rights, caller, result: dict) -> dict:
    queues = [q for q in api.storage.list_queues() if not q.archived and device_rights.sees(rights, q)]
    ids = {q.id for q in queues}
    from ccc.models import QueueStatus

    return dict(result, conversations=len(queues), running=sum(q.status == QueueStatus.RUNNING for q in queues),
                needs_approval=len(ids & set(api.storage.queues_waiting_for_approval())),
                update=None, restart_needed=False)  # updating ccc is the admin's


def _groups(api, rights, caller, result: dict) -> dict:
    seen = device_rights.visible_ids(api.storage, rights)
    own = {name for queue_id, name in api.storage.conversation_groups().items() if queue_id in seen}
    return dict(result, own=sorted(own, key=str.casefold))


def _projects(api, rights, caller, result: list) -> list:
    return [path for path in result if device_rights.sees_path(rights, path)]


def _accounts(api, rights, caller, result: dict) -> dict:
    listed = [a for a in result["accounts"] if a["name"] in rights.accounts]
    default = result["default"] if result["default"] in rights.accounts else (listed[0]["name"] if listed else "")
    return dict(result, accounts=listed, default=default)


def _allowed_folders(api, rights, caller, result: dict) -> dict:
    return dict(result, folders=[str(f) for f in device_rights.allowed_folders(api.storage, rights)], roots=True)


def _devices(api, rights, caller, result: dict) -> dict:
    return dict(result, devices=[d for d in result["devices"] if d["id"] == caller])


# (method, route pattern) → (check, filter). Routes of one conversation (CONVERSATION…) are open with the
# conversation check, except those in CLOSED_CONVERSATION_ROUTES; POST …/account checks the account too.
OPEN: dict[tuple[str, str], tuple[Callable, Callable | None]] = {
    ("GET", "/me"): (_open, None),
    ("GET", "/status"): (_open, _status),
    ("GET", "/conversations"): (_open, _by_id("id")),
    ("POST", "/conversations"): (_create, None),
    ("POST", "/tasks/(\\d+)"): (_task, None),
    ("DELETE", "/tasks/(\\d+)"): (_task, None),
    ("POST", "/tasks/(\\d+)/move"): (_task, None),
    ("GET", "/groups"): (_open, _groups),
    ("GET", "/permissions"): (_open, _by_id("conversation_id")),
    ("POST", "/permissions/(\\d+)"): (_approval, None),
    ("GET", "/search"): (_open, _by_id("conversation_id")),
    ("GET", "/waiting"): (_open, _by_id("conversation_id")),
    ("GET", "/usage"): (_account_query, None),
    ("GET", "/projects"): (_open, _projects),
    ("GET", "/sessions"): (_folder_and_account, None),
    ("GET", "/mcp-servers"): (_folder_and_account, None),
    ("GET", "/launch-options"): (_open, None),
    ("GET", "/accounts"): (_open, _accounts),
    ("GET", "/allowed-folders"): (_open, _allowed_folders),
    ("GET", "/launch-presets"): (_open, None),
    ("GET", "/prompt-presets"): (_open, None),
    ("GET", "/devices"): (_open, _devices),
    ("DELETE", "/devices/(\\d+)"): (_own_device, None),
    ("GET", "/workflow-templates"): (_open, None),
    ("POST", "/reviews/(\\d+)/apply"): (_review, None),
    ("POST", CONVERSATION + "/account"): (_move, None),
}
# Routes of one conversation a restricted device may not use although it sees the conversation.
CLOSED_CONVERSATION_ROUTES: set[tuple[str, str]] = set()


def rule(method: str, pattern: str) -> tuple[Callable, Callable | None] | None:
    """What guards this route for a restricted device; None = closed to it."""
    found = OPEN.get((method, pattern))
    if found is not None:
        return found
    if pattern.startswith(CONVERSATION) and (method, pattern) not in CLOSED_CONVERSATION_ROUTES:
        return _conversation, None
    return None


def check(api, rights: Rights, caller: int | None, method: str, pattern: str, ids, query, body) -> Callable | None:
    """Raise unless the restricted device may make this request; the filter for its answer (or None)."""
    found = rule(method, pattern)
    if found is None:
        raise forbidden()
    guard, cut = found
    guard(api, rights, caller, ids, query, body)
    return cut


def cut_down(api, rights: Rights, caller: int | None, cut: Callable | None, result):
    return result if cut is None else cut(api, rights, caller, result)


def event(change: dict | None, seen_before: set[int], seen_now: set[int]) -> dict | None:
    """The events stream's change as a restricted device may see it: only its conversations; one it no longer
    sees is removed, one it newly sees is changed; ccc's own news (an update, the workflows) is not for it."""
    change = change or {}
    changed = {i for i in change.get("conversations", []) if i in seen_now} | (seen_now - seen_before)
    removed = {i for i in change.get("removed", []) if i in seen_before} | (seen_before - seen_now)
    if not changed and not removed:
        return None
    return {"conversations": sorted(changed), "removed": sorted(removed - changed)}
