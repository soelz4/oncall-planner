"""A quarter-hour worker for the same Deployment as the dashboard."""

from datetime import datetime
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Event
import time

import psycopg

from app.notif.storage import Store, connect
from app.notif.planning import TEHRAN

INTERVAL = 15 * 60
RUN_TIMEOUT = 10 * 60
HEARTBEAT = Path('/tmp/notif-worker-heartbeat')


def sending_enabled():
    return os.getenv('REMINDERS_ENABLED', 'false').lower() == 'true'


def next_check(timestamp):
    return (int(timestamp) // INTERVAL + 1) * INTERVAL


def run_worker():
    from app.notif.service import log

    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    due = time.time()  # Recover any missed delivery immediately after a restart.
    while not stop.is_set():
        HEARTBEAT.touch()
        if time.time() < due:
            stop.wait(min(30, max(0, due - time.time())))
            continue
        mode = '--send' if sending_enabled() else '--dry-run'
        run = None
        try:
            with connect() as connection:
                store = Store(connection)
                store.initialize()
                run = store.start_run(mode[2:])
            with subprocess.Popen([sys.executable, 'manage.py', 'oncall_reminders', mode]) as child:
                deadline = time.monotonic() + RUN_TIMEOUT
                while child.poll() is None:
                    HEARTBEAT.touch()
                    if stop.wait(1) or time.monotonic() >= deadline:
                        child.terminate()
                        try:
                            child.wait(timeout=20)
                        except subprocess.TimeoutExpired:
                            child.kill()
                        break
                code = child.wait()
            with connect() as connection:
                Store(connection).finish_run(run, code)
        except (psycopg.Error, OSError) as error:
            log('worker_failed', error=type(error).__name__)
        due = next_check(time.time())
        log('next_check', at=datetime.fromtimestamp(due, TEHRAN).isoformat())
    return 0
