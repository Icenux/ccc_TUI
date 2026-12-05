"""What the parts of ccc's HTTP API (ccc.api, ccc.api_agents,
ccc.api_views) share: the error they raise, reading a request, writing
times, and a route of the route table."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from functools import cache
from http import HTTPStatus

from ccc import profiles
from ccc.i18n import _


class ApiError(Exception):
    def __init__(self, status: HTTPStatus, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def route(pattern: str, handler, method: str = "GET", status: HTTPStatus = HTTPStatus.OK):
    r"""A route: (method, path after /api/v1, status, handler(ids, query, body)).
    A `(\d+)` of the pattern is passed in `ids` as an int, any other group as text (ids_of)."""
    return method, re.compile(pattern), status, handler


_GROUP = re.compile(r"\(([^()]*)\)")
MAX_ID_DIGITS = 18  # what SQLite keeps as an integer; a longer number is no id of anything


@cache
def _numeric_groups(pattern: str) -> tuple[bool, ...]:
    return tuple(group == r"\d+" for group in _GROUP.findall(pattern))


def ids_of(match: re.Match) -> list | None:
    r"""The groups of a matched route for its handler: an int for a `(\d+)` group only — an agent may be named
    `007`, and a subagent run's id may be all digits. None for a number too long to be an id (the route's 404)."""
    ids: list = []
    for numeric, value in zip(_numeric_groups(match.re.pattern), match.groups()):
        if not numeric:
            ids.append(value)
        elif len(value) > MAX_ID_DIGITS:
            return None
        else:
            ids.append(int(value))
    return ids


def account_of(value) -> str:
    """The Claude account a request names (`account`, a name from GET /accounts): left out or "" is the one
    ccc was started with. 404 for one that isn't listed."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError(HTTPStatus.BAD_REQUEST, _("account must be a text."))
    name = value.strip()
    if name and profiles.get(name) is None:
        raise ApiError(HTTPStatus.NOT_FOUND, _("No account '{name}'.").format(name=name))
    return name


def fingerprint(secret: str) -> str:
    """What ccc keeps of a token or a pairing code instead of the secret itself: its SHA-256."""
    return hashlib.sha256(secret.encode()).hexdigest()


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def text_of(body: dict, key: str) -> str:
    value = body.get(key)
    return value if isinstance(value, str) else ""


def flag_of(body: dict, key: str, default: bool) -> bool:
    """A switch of a request's body: true or false, `default` when left out (or null). Anything else is 400 —
    read loosely, the text "false" would switch it on."""
    value = body.get(key)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ApiError(HTTPStatus.BAD_REQUEST, _("{name} must be true or false.").format(name=key))
    return value


def int_of(query: dict[str, str], key: str) -> int | None:
    raw = query.get(key)
    if raw is None or raw == "":  # `?limit=` is "not given", as before blank values were kept
        return None
    if not re.fullmatch(r"-?\d+", raw):
        raise ApiError(HTTPStatus.BAD_REQUEST, _("{name} must be a number.").format(name=key))
    return int(raw)
