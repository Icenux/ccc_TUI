"""`ccc notifications` — ccc's own notifications (#268, ccc.local_notify) from the terminal: the newest ones,
or every new one as it comes (--follow), as text or one JSON object per line (--json). With --follow over SSH
another computer gets them without ccc installed there (help: notifications.md); --sound writes ccc's sound
(WAV) to stdout for it."""
from __future__ import annotations

import argparse
import json
import sys
import time

from ccc import local_notify
from ccc.i18n import _


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "notifications", help=_("ccc's notifications: the newest ones, or every new one as it comes (--follow)"))
    parser.add_argument("-n", "--limit", type=int, default=20, help=_("how many of the newest (default 20)"))
    parser.add_argument("--follow", action="store_true", help=_("then wait and print every new one"))
    parser.add_argument("--json", action="store_true", help=_("one JSON object per line"))
    parser.add_argument("--read", action="store_true", help=_("mark them all read (as opening the view does)"))
    parser.add_argument("--sound", action="store_true", help=_("write ccc's notification sound (WAV) to stdout"))


def _line(row: dict, as_json: bool) -> str:
    if as_json:
        return json.dumps({"id": row["id"], "at": row["at"], "category": row["category"],
                           "title": local_notify.title(row["category"]), "text": row["text"]}, ensure_ascii=False)
    return f"{row['at'].replace('T', ' ')}  {local_notify.title(row['category'])}: {row['text']}"


def run(storage, args: argparse.Namespace, sleep=time.sleep, rounds: int | None = None) -> int:
    """`rounds`: how many looks --follow takes (tests); None = until stopped."""
    if args.sound:
        sys.stdout.buffer.write(local_notify.sound_path().read_bytes())
        sys.stdout.buffer.flush()
        return 0
    if args.read:
        storage.mark_notifications_read()
        return 0
    rows = list(reversed(storage.list_notifications(limit=max(args.limit, 0)))) if args.limit > 0 else []
    for row in rows:
        print(_line(row, args.json), flush=True)
    if not args.follow:
        if not rows and not args.json:
            print(_("No notifications yet."))
        return 0
    last = storage.last_notification_id()
    try:
        while rounds is None or rounds > 0:
            sleep(local_notify.POLL_SECONDS)
            for row in storage.list_notifications(after=last):
                print(_line(row, args.json), flush=True)
                last = row["id"]
            if rounds is not None:
                rounds -= 1
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    return 0
