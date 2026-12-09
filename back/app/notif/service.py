import argparse
from collections import defaultdict
from datetime import datetime, time, timedelta
import json
import os
import sys

import psycopg

from app.notif.mattermost import Mattermost, MattermostError
from app.notif.planning import TEHRAN, history_updates, reminders
from app.notif.storage import Store, connect


def log(event, **fields):
    print(json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)


def deliver(store, candidates, client_factory=Mattermost):
    sent = skipped = failures = recovered = 0
    pending = []
    for reminder, message in candidates:
        record = store.get(reminder.email, reminder.start, getattr(reminder, 'history_id', 0))
        if record and record["status"] == "sent":
            skipped += 1
        else:
            pending.append((reminder, message, record))
    if not pending:
        return {"sent": 0, "skipped": skipped, "recovered": 0, "failed": 0}
    try:
        client = client_factory()
    except (MattermostError, ValueError, KeyError) as error:
        for reminder, _, _ in pending:
            attempt = store.start_attempt(reminder.email, getattr(reminder, 'kind', 'scheduled'),
                                          reminder.start, getattr(reminder, 'revision', 0))
            store.finish_attempt(attempt, "failed", getattr(error, "status_code", None), str(error))
        log("mattermost_unavailable", error=str(error))
        return {"sent": 0, "skipped": skipped, "recovered": 0, "failed": len(pending)}
    for reminder, message, record in pending:
        attempt = store.start_attempt(reminder.email, getattr(reminder, 'kind', 'scheduled'),
                                      reminder.start, getattr(reminder, 'revision', 0))
        try:
            if record:
                post_id = client.recover(record)
                if post_id:
                    store.sent(record, post_id)
                    store.finish_attempt(attempt, "recovered", client.last_status)
                    recovered += 1
                    continue
            channel_id = record["channel_id"] if record else client.direct_channel(reminder.email)
            record = store.prepare(reminder, channel_id)
            post_id = client.send(record, message)
            store.sent(record, post_id)
            store.finish_attempt(attempt, "sent", client.last_status)
            sent += 1
            log("sent", email=reminder.email, start=reminder.start.isoformat())
        except (MattermostError, ValueError, KeyError) as error:
            store.finish_attempt(attempt, "failed", getattr(error, "status_code", None), str(error))
            failures += 1
            if record:
                store.failed(record, error)
            log("delivery_failed", email=reminder.email, start=reminder.start.isoformat(), error=str(error))
    return {"sent": sent, "skipped": skipped, "recovered": recovered, "failed": failures}


def cover_due_reminders(store, updates, planned, now, reminder_time):
    """An update received inside the reminder window can satisfy that same reminder."""
    received = defaultdict(list)
    deferred = set()
    for update in updates:
        record = store.get(update.email, update.start, update.history_id)
        if record:
            received[update.email].append((set(update.dates), record))
    today = now.astimezone(TEHRAN).date()
    for reminder in planned:
        eligible = datetime.combine(reminder.start - timedelta(days=1), reminder_time, TEHRAN)
        dates = set()
        for duty in reminder.duties:
            first = max(duty.start, today)
            dates.update(first + timedelta(days=i) for i in range((duty.end - first).days + 1))
        for remaining, record in received[reminder.email]:
            if dates and dates <= remaining and record['updated_at'] >= eligible:
                if record['status'] != 'sent':
                    # The update may have been accepted before a lost HTTP response.
                    deferred.add((reminder.email, reminder.start))
                    break
                existing = store.get(reminder.email, reminder.start)
                if not existing or existing['status'] != 'sent':
                    covered = store.prepare(reminder, record['channel_id'])
                    store.sent(covered, record['post_id'])
                break
    return deferred


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="Private Mattermost reminders from registered PostgreSQL history")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--send", action="store_true", help="Enable real delivery and the job's own delivery ledger")
    mode.add_argument("--dry-run", action="store_true", help="Preview only (default); no HTTP calls or database writes")
    parser.add_argument("--now", help="Preview another ISO timestamp with UTC offset; dry-run only")
    args = parser.parse_args(argv)
    if args.send and args.now:
        parser.error("--now is only available in dry-run mode")
    try:
        now = datetime.fromisoformat(args.now) if args.now else datetime.now(TEHRAN)
        if now.tzinfo is None:
            raise ValueError("--now needs a UTC offset")
        reminder_time = time.fromisoformat(os.getenv("REMINDER_TIME", "11:00"))
        if reminder_time.tzinfo:
            raise ValueError("REMINDER_TIME must be a local Tehran time without a UTC offset")
        with connect() as connection:
            store = Store(connection)
            if args.send and not store.acquire():
                log("already_running")
                return 0
            assignments, members, histories = store.snapshot(include_histories=True)
            planned, errors = reminders(assignments, members, now, reminder_time)
            updates, update_errors = history_updates(assignments, members, histories, now)
            errors = sorted(set(errors + update_errors))
            for error in errors:
                log("planning_error", error=error)
            available = store.available()
            if not args.send:
                skipped = 0
                for reminder in [*updates, *planned]:
                    record = store.get(reminder.email, reminder.start, getattr(reminder, 'history_id', 0)) if available else None
                    if record and record["status"] == "sent":
                        skipped += 1
                        continue
                    log("preview", email=reminder.email, start=reminder.start.isoformat(), message=reminder.message())
                log("summary", dry_run=True, planned=len(planned), updates=len(updates), skipped=skipped, errors=len(errors))
                return int(bool(errors))
            store.initialize()
            update_result = deliver(store, [(update, update.message()) for update in updates])
            deferred = cover_due_reminders(store, updates, planned, now, reminder_time)
            candidates = [(reminder, reminder.message()) for reminder in planned
                          if (reminder.email, reminder.start) not in deferred]
            result = deliver(store, candidates)
            log("summary", dry_run=False, planning_errors=len(errors), updates=update_result,
                deferred=len(deferred), **result)
            return int(bool(errors or result["failed"] or update_result['failed']))
    except (psycopg.Error, ValueError, MattermostError) as error:
        # Database connection exceptions may contain deployment details. Never log a DSN/token.
        log("job_failed", error=type(error).__name__ if isinstance(error, psycopg.Error) else str(error))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
