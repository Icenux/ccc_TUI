"""What `ccc review`, `ccc goal` and `ccc workflow` share: each asks the
daemon for something that runs in rounds, lists what there is, and can
wait for the end (--wait)."""
from __future__ import annotations

import functools
import time
from collections.abc import Callable

from ccc.routines_cli import conversation_id


def command_runner(run: Callable) -> Callable:
    """A subcommand's run(storage, args, sleep): a ValueError is a message
    for the user and exit code 1; a command it doesn't know is 2."""
    @functools.wraps(run)
    def wrapper(storage, args, sleep=time.sleep) -> int:
        try:
            code = run(storage, args, sleep)
        except ValueError as error:
            print(error)
            return 1
        return 2 if code is None else code
    return wrapper


def print_list(storage, conversation: str | None, fetch: Callable, line: Callable, empty: str) -> int:
    """`… list [conversation]`: one line each, newest first as `fetch`
    gives them (of every conversation without one named)."""
    queue_id = conversation_id(storage, conversation, include_archived=True) if conversation else None
    items = fetch(queue_id)
    for item in items:
        print(line(item))
    if not items:
        print(empty)
    return 0


def wait_for(ended: Callable[[], int | None], sleep: Callable, seconds: float) -> int:
    """Ask `ended` every `seconds` until it gives the exit code."""
    while True:
        code = ended()
        if code is not None:
            return code
        sleep(seconds)
