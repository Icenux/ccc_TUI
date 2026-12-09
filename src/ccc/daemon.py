from __future__ import annotations

import asyncio
import logging
import signal
import time
from datetime import date

from ccc import i18n, watch
from ccc.backup import daily_backup, default_backup_dir
from ccc.heartbeat import HEARTBEAT_SECONDS, beat
from ccc.notify import CAT_UPDATES, Notifier
from ccc.analytics_archive import ARCHIVE_CHECK_SECONDS, archive, configured_folder
from ccc.orchestrator import Orchestrator, RunFn
from ccc.runner import execute
from ccc.session_usage import USAGE_POLL_SECONDS, UsageCollector
from ccc.storage import Storage

logger = logging.getLogger(__name__)


async def heartbeat_loop(storage: Storage, interval: float = HEARTBEAT_SECONDS) -> None:
    while True:
        try:
            beat(storage)
            # Notifications and notes follow the language set in the TUI.
            i18n.load(storage)
        except Exception:  # a locked DB moment must not kill the loop
            logger.exception("heartbeat write failed")
        await asyncio.sleep(interval)


UPGRADE_CHECK_SECONDS = 60.0


async def upgrade_loop(storage: Storage, stop: asyncio.Event, interval: float = UPGRADE_CHECK_SECONDS) -> None:
    """The package was upgraded under the daemon (pacman / apt restart nothing): stop, so that systemd starts it
    again on the new code (main exits with updates.UPGRADED_EXIT). Only under systemd — nothing else would start
    it again — and only while no task runs: stopping the daemon stops its headless tasks."""
    from ccc import updates

    while True:
        await asyncio.sleep(interval)
        try:
            if not (updates.under_systemd() and updates.upgraded_under_me()):
                continue
            if updates.running_task_reason(storage):
                continue  # once the task is done
        except Exception:
            logger.exception("checking for an upgrade failed")
            continue
        logger.info("ccc was upgraded to %s — restarting the daemon", updates.version_on_disk())
        stop.set()
        return


API_CHECK_SECONDS = 30.0


async def api_loop(interval: float = API_CHECK_SECONDS) -> None:
    """The phone's API (ccc-api.service) is a unit of its own that nothing but the user's login scripts starts: when
    it stays down (not started after a boot, killed by the OOM killer past the restart limit), the app can't connect
    and nothing says why. Start it again when it is enabled but not running; log once per outage."""
    from ccc import pairing

    down = False
    while True:
        await asyncio.sleep(interval)  # first: let the units come up by themselves, and tests finish
        try:
            started = await asyncio.to_thread(pairing.ensure_api_running)
        except Exception:
            logger.exception("checking ccc-api.service failed")
            continue
        if started is None:
            down = False
        elif started:
            logger.warning("ccc-api.service was enabled but not running — started it")
            down = False
        elif not down:
            down = True
            logger.error("ccc-api.service is enabled but not running and could not be started (retrying)")


BACKUP_CHECK_SECONDS = 3600.0


async def backup_loop(db_path: str, out_dir, interval: float = BACKUP_CHECK_SECONDS,
                      notifier: Notifier | None = None) -> None:
    """Check hourly; daily_backup itself makes at most one backup a day. A failure
    is told (category Health) once a day, not every hour."""
    told_on = None
    while True:
        try:
            path = await asyncio.to_thread(daily_backup, db_path, out_dir)
            if path is not None:
                logger.info("database backed up to %s", path)
        except Exception as exc:
            logger.exception("database backup failed")
            if notifier is not None and told_on != date.today():
                # Telling reads its settings from the same database that may be the trouble: a failure here
                # must not end the loop (no backups from then on, and nothing would say so).
                try:
                    await asyncio.to_thread(watch.backup_failed, notifier, exc)
                    told_on = date.today()
                except Exception:
                    logger.exception("telling about the failed backup failed")
        await asyncio.sleep(interval)


async def desktop_loop(storage: Storage, interval: float | None = None) -> None:
    """ccc's notifications onto the desktop of this machine, with its sound (#268, ccc.local_notify)."""
    from ccc import local_notify

    delivery = local_notify.DesktopDelivery(storage)
    while True:
        try:
            await asyncio.to_thread(delivery.tick)
        except Exception:
            logger.exception("showing notifications on the desktop failed")
        await asyncio.sleep(interval or local_notify.POLL_SECONDS)


async def usage_loop(storage: Storage, interval: float = USAGE_POLL_SECONDS) -> None:
    """Token usage of remote-control conversations, from their transcripts."""
    collector = UsageCollector()
    while True:
        try:
            await asyncio.to_thread(collector.collect, storage)
        except Exception:
            logger.exception("reading remote-control token usage failed")
        await asyncio.sleep(interval)


async def archive_loop(storage: Storage, interval: float = ARCHIVE_CHECK_SECONDS) -> None:
    """Hourly: archive months that have ended, when a folder is set."""
    while True:
        try:
            folder = configured_folder(storage)
            added = await asyncio.to_thread(archive, storage, folder) if folder else []
            for year, month in added:
                logger.info("Analytics: %04d-%02d archived to %s", year, month, folder)
        except Exception:
            logger.exception("archiving analytics failed")
        await asyncio.sleep(interval)


async def tiles_loop(storage: Storage, interval: float | None = None) -> None:
    """Every 10 s: what runs in the boards' shell tiles, to offer it again after a restart (#412); every
    30 s their screens, when that's turned on. Here, not in the TUI: also for boards in the background and
    while the TUI is closed."""
    from ccc import tile_resume

    interval = interval or tile_resume.TICK_SECONDS
    next_history = 0.0
    while True:
        try:
            await asyncio.to_thread(tile_resume.tick, storage)
            if time.monotonic() >= next_history:
                next_history = time.monotonic() + tile_resume.HISTORY_SECONDS
                await asyncio.to_thread(tile_resume.save_histories, storage)
        except Exception:
            logger.exception("looking at the shell tiles failed")
        await asyncio.sleep(interval)


EVENTS_CHECK_SECONDS = 3.0


async def events_loop(storage: Storage, interval: float = EVENTS_CHECK_SECONDS) -> None:
    """Events of ccc nothing in ccc does (#415, ccc_events.Watcher): a conversation's worktree that is gone, the
    agent in a shell tile that changed its state — for the workflows with a `ccc` trigger."""
    from ccc import ccc_events

    watcher = ccc_events.Watcher()
    while True:
        try:
            await asyncio.to_thread(watcher.tick, storage)
        except Exception:
            logger.exception("looking for ccc's events failed")
        await asyncio.sleep(interval)


ROUTINE_CHECK_SECONDS = 20.0


async def routines_loop(storage: Storage, interval: float = ROUTINE_CHECK_SECONDS,
                        notifier: Notifier | None = None) -> None:
    """Queue the routines that are due (ccc.routines); the queues' own
    runtimes pick their tasks up."""
    from ccc import routines

    while True:
        try:
            fired = await asyncio.to_thread(routines.tick, storage)
            for routine, status in fired:
                logger.info("routine %d (%s): %s", routine.id, routine.name, status)
            if notifier is not None and fired:
                await asyncio.to_thread(watch.routines_tell, notifier, fired)
        except Exception:
            logger.exception("running routines failed")
        await asyncio.sleep(interval)


REVIEW_CHECK_SECONDS = 10.0


async def reviews_loop(storage: Storage, notifier: Notifier, interval: float = REVIEW_CHECK_SECONDS) -> None:
    """Run the reviews that wait (ccc.reviews) once their conversation is idle."""
    from ccc import reviews

    reviews.recover_interrupted(storage)  # this daemon is the only one that runs them: none is running yet
    while True:
        try:
            for review in await reviews.tick(storage, notifier=notifier):
                logger.info("review %d of queue %d: %s %s", review.id, review.queue_id, review.status.value,
                            review.verdict.value if review.verdict else "")
        except Exception:
            logger.exception("running reviews failed")
        await asyncio.sleep(interval)


GOAL_CHECK_SECONDS = 5.0


async def goals_loop(storage: Storage, notifier: Notifier, interval: float = GOAL_CHECK_SECONDS) -> None:
    """Move the goal loops on (ccc.goals): check, review, next round."""
    from ccc import goals

    while True:
        try:
            for goal in await goals.tick(storage, notifier):
                logger.info("goal %d of queue %d: %s after %d round(s)", goal.id, goal.queue_id, goal.status.value,
                            goal.round)
        except Exception:
            logger.exception("running goal loops failed")
        await asyncio.sleep(interval)


WORKFLOW_CHECK_SECONDS = 5.0


async def workflows_loop(storage: Storage, notifier: Notifier, interval: float = WORKFLOW_CHECK_SECONDS) -> None:
    """Advance the multi-agent workflows (ccc.workflows), each in its own task."""
    from ccc import workflows

    while True:
        try:
            await workflows.tick(storage, notifier)
        except Exception:
            logger.exception("running workflows failed")
        await asyncio.sleep(interval)


PIPELINE_CHECK_SECONDS = 2.0


async def pipelines_loop(storage: Storage, notifier: Notifier, interval: float = PIPELINE_CHECK_SECONDS) -> None:
    """Start the workflows (ccc.pipelines, #222) that are due or queued, each run in its own task."""
    from ccc import pipelines

    pipelines.recover_interrupted(storage)  # this daemon is the only one that runs them: none is running yet
    while True:
        try:
            for run in await pipelines.tick(storage, notifier):
                logger.info("workflow run %d (%s, %s) started", run.id, run.pipeline, run.trigger)
        except Exception:
            logger.exception("running workflows failed")
        await asyncio.sleep(interval)


WATCH_CHECK_SECONDS = 30.0
HEALTH_CHECK_SECONDS = 6 * 3600.0


async def watch_loop(storage: Storage, notifier: Notifier, db_path: str, interval: float = WATCH_CHECK_SECONDS,
                     health_interval: float = HEALTH_CHECK_SECONDS) -> None:
    """Devices signed out, the doctor's new warnings and the daily
    summary (ccc.watch); an update whose install failed (install_failure_tick)."""
    next_health = 0.0
    while True:
        try:
            await asyncio.to_thread(watch.devices_tick, storage, notifier)
            await asyncio.to_thread(watch.digest_tick, storage, notifier)
            await asyncio.to_thread(install_failure_tick, storage, notifier)
            if time.monotonic() >= next_health:
                next_health = time.monotonic() + health_interval
                await asyncio.to_thread(watch.health_tick, storage, notifier, db_path)
        except Exception:
            logger.exception("watching devices / health failed")
        await asyncio.sleep(interval)


UPDATE_FIRST_CHECK_SECONDS = 120.0


async def update_loop(storage: Storage, notifier: Notifier, interval: float = None) -> None:
    """Look for a new release on GitHub (ccc.updates) now and then and
    tell Telegram / Discord once per new version; the TUI and the phone read
    what was found from the settings."""
    from ccc import updates

    # Every 24 hours (#306), counted from the last look — a restart doesn't look again sooner.
    try:
        first = updates.seconds_until_next_check(storage)
    except Exception:  # a locked database at start must not mean no update checks until the next restart
        logger.exception("reading the time of the last update check failed")
        first = 0.0
    await asyncio.sleep(max(UPDATE_FIRST_CHECK_SECONDS, first))
    while True:
        try:
            await asyncio.to_thread(update_tick, storage, notifier)
        except Exception:
            logger.exception("looking for a ccc update failed")
        await asyncio.sleep(interval or updates.CHECK_SECONDS)


def update_tick(storage: Storage, notifier: Notifier, repo=None, latest=None) -> str | None:
    """One look; returns the notice it sent (for tests)."""
    from ccc import updates

    if not updates.check_enabled(storage):
        return None
    state = updates.check(storage, *([repo] if repo else [updates.PROJECT_DIR]), *([latest] if latest else []))
    if not state.available or state.version == state.notified_version:
        return None
    text = updates.notice(state)
    if not notifier.send_now(text, CAT_UPDATES):
        # Not sent (the network, Telegram down): don't mark the version as told, or nobody ever hears of it —
        # the next look tries again.
        return None
    state.notified_version = state.version
    updates.save(storage, state)
    return text


def install_failure_tick(storage: Storage, notifier: Notifier) -> str | None:
    """An update started from the Update window or the phone failed (or never finished): tell Telegram /
    Discord, once — whoever started it may have walked away, and the window says so only when it is open.
    Returns the notice it sent (for tests)."""
    from ccc import updates

    text = updates.untold_failure(storage)
    if text is None:
        return None
    text = "⚠️ " + text
    if not notifier.send_now(text, CAT_UPDATES):
        return None  # not sent (the network, nothing configured): the next look tries again
    updates.failure_told(storage)
    return text


async def _run(db_path: str, run_fn: RunFn = execute) -> bool:
    """Run until stopped; True when it stopped because ccc was upgraded under it (upgrade_loop)."""
    storage = Storage(db_path)
    i18n.load(storage)
    notifier = Notifier(storage)
    orchestrator = Orchestrator(storage, run_fn=run_fn, notifier=notifier)
    await orchestrator.start_all()
    logger.info("ccc daemon started, db=%s, queues=%d", db_path, len(orchestrator.runtimes))
    from ccc import ccc_events, updates

    ccc_events.daemon_started(storage, updates.installed_version())

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop_event.set)

    loops = [
        _watched(heartbeat_loop(storage), "heartbeat"),
        _watched(backup_loop(db_path, default_backup_dir(db_path), notifier=notifier), "backups"),
        _watched(usage_loop(storage), "usage"),
        _watched(desktop_loop(storage), "desktop notifications"),
        _watched(archive_loop(storage), "archives"),
        _watched(routines_loop(storage, notifier=notifier), "routines"),
        _watched(reviews_loop(storage, notifier), "reviews"),
        _watched(goals_loop(storage, notifier), "goals"),
        _watched(workflows_loop(storage, notifier), "workflows"),
        _watched(pipelines_loop(storage, notifier), "pipelines"),
        _watched(update_loop(storage, notifier), "updates"),
        _watched(watch_loop(storage, notifier, db_path), "watch"),
        _watched(api_loop(), "api"),
        _watched(tiles_loop(storage), "shell tiles"),
        _watched(events_loop(storage), "ccc events"),
    ]
    upgrades = _watched(upgrade_loop(storage, stop_event), "upgrades")
    await stop_event.wait()
    upgraded = upgrades.done() and not upgrades.cancelled() and upgrades.exception() is None
    logger.info("ccc daemon shutting down")
    for task in (*loops, upgrades):
        task.cancel()
    await orchestrator.stop_all()
    # The notices of the last moments ("queue finished", an error) are sent in threads of their own: let them
    # get out before the process ends — but a network that hangs must not hold the shutdown.
    try:
        await asyncio.wait_for(notifier.drain(), NOTIFY_DRAIN_SECONDS)
    except Exception:  # noqa: BLE001 — also a timeout; nothing more to do about a notice at shutdown
        logger.warning("the last notifications were not all sent")
    return upgraded


NOTIFY_DRAIN_SECONDS = 5.0


def _watched(loop, name: str) -> asyncio.Task:
    """One of the daemon's loops as a task. They run until cancelled and handle their own errors; one that
    ends anyway (an exception outside its try) would otherwise stop silently — no backups, no update checks —
    with nothing in the log until the daemon is restarted: say it."""
    task = asyncio.create_task(loop, name=name)
    task.add_done_callback(_log_ended)
    return task


def _log_ended(task: asyncio.Task) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("the daemon's %s loop stopped on an error and does not run any more: %r", task.get_name(), exc,
                     exc_info=exc)


def run_daemon(db_path: str, run_fn: RunFn = execute) -> bool:
    return asyncio.run(_run(db_path, run_fn))


def main() -> None:
    from ccc.cli import default_db_path

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if run_daemon(str(default_db_path())):
        import sys

        from ccc.updates import UPGRADED_EXIT

        sys.exit(UPGRADED_EXIT)  # systemd starts it again, on the new code


if __name__ == "__main__":
    main()
