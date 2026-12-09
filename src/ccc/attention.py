"""Which conversations need you right now: where the jump key (Alt+N)
goes, and the count on a board's tab. The same states as the markers in the
Conversations list (tui.layout.queue_marker): a tool approval waiting, an
error, paused at a usage limit, a finished run you haven't seen yet."""
from __future__ import annotations

from dataclasses import dataclass

from ccc.i18n import N_
from ccc.models import QueueStatus

APPROVAL, ERROR, LIMIT, DONE = "approval", "error", "limit", "done"
# Most urgent first: the jump key goes to the first one.
ORDER = (APPROVAL, ERROR, LIMIT, DONE)
LABELS = {
    APPROVAL: N_("waits for approval"),
    ERROR: N_("error"),
    LIMIT: N_("paused at a limit"),
    DONE: N_("done"),
}


@dataclass(frozen=True)
class Waiting:
    queue_id: int
    name: str
    kind: str


def waiting(storage, exclude: int | None = None) -> list[Waiting]:
    """Conversations (not archived, not `exclude` — the one you're looking
    at) that need you, most urgent first."""
    approvals = storage.queues_waiting_for_approval()
    unseen = storage.unseen_queue_ids()
    found = []
    for queue in storage.list_queues():
        if queue.archived or queue.id == exclude:
            continue
        if queue.id in approvals:
            kind = APPROVAL
        elif queue.status == QueueStatus.BLOCKED_ERROR:
            kind = ERROR
        elif queue.status in (QueueStatus.PAUSED_LIMIT, QueueStatus.WAITING_RETRY):
            kind = LIMIT
        elif queue.id in unseen and queue.status == QueueStatus.IDLE:
            kind = DONE
        else:
            continue
        found.append(Waiting(queue.id, queue.name, kind))
    return sorted(found, key=lambda w: ORDER.index(w.kind))

