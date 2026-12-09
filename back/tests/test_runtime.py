import os
import signal
import subprocess
import sys
import time

import pytest

from config.runtime import supervise


def test_unexpected_child_exit_stops_sibling(tmp_path):
    pid_file = tmp_path / 'helper.pid'
    helper = "import os,time,pathlib; pathlib.Path(%r).write_text(str(os.getpid())); time.sleep(30)" % str(pid_file)
    assert supervise([[sys.executable, '-c', helper], [sys.executable, '-c', 'import time; time.sleep(.5)']]) == 1
    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_shutdown_signal_reaches_both_processes(tmp_path):
    files = [tmp_path / 'web.pid', tmp_path / 'worker.pid']
    commands = [[sys.executable, '-c', "import os,time,pathlib; pathlib.Path(%r).write_text(str(os.getpid())); time.sleep(30)" % str(file)] for file in files]
    process = subprocess.Popen([sys.executable, '-c', 'from config.runtime import supervise; raise SystemExit(supervise(%r))' % commands])
    try:
        deadline = time.monotonic() + 10
        while not all(file.exists() for file in files) and time.monotonic() < deadline:
            time.sleep(.05)
        assert all(file.exists() for file in files)
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=10) == 0
        for file in files:
            with pytest.raises(ProcessLookupError):
                os.kill(int(file.read_text()), 0)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
