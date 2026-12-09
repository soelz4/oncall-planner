"""Supervise the API and its periodic reminder helper in one backend container."""
import os
import signal
import subprocess
import sys
import time

WEB = ['gunicorn', 'config.wsgi:application', '--bind', '0.0.0.0:8080',
       '--workers', '1', '--threads', '4', '--timeout', '120', '--access-logfile', '-']


def supervise(commands):
    children = []
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    code = 0
    try:
        for command in commands:
            children.append(subprocess.Popen(command, start_new_session=True))
        while not stopping:
            if any(child.poll() is not None for child in children):
                code = 1  # A helper must not silently disappear while the API remains healthy.
                break
            time.sleep(.25)
    finally:
        for child in children:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + 25
        for child in children:
            try:
                child.wait(timeout=max(.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                pass
            # Also reap a job left behind by a terminated helper.
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return code


def main():
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    from django.conf import settings

    commands = [WEB]
    if settings.DATABASES['default']['ENGINE'] == 'django.db.backends.postgresql':
        commands.append([sys.executable, 'manage.py', 'oncall_reminders', '--loop'])
    return supervise(commands)


if __name__ == '__main__':
    raise SystemExit(main())
