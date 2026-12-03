"""A server started by a supervisor (local.py, the desktop app) stops when the supervisor is gone.

The supervisor gives each child a stdin pipe that only it holds and never writes to. With ARCANE_STOP_WITH_PARENT=1,
stop_with_parent() reads that stdin in a background thread; when it ends (the supervisor exited, crashed, was killed,
or closed it to stop the child) the server stops as on Ctrl-C: aiohttp's run_app shuts down cleanly. This works the
same on every OS, unlike a parent-death signal (Linux only).
"""

from __future__ import annotations

import _thread
import os
import signal
import sys
import threading
import time

STOP_WITH_PARENT = "ARCANE_STOP_WITH_PARENT"
_POLL_S = 0.05  # how often a watcher that saw stdin end looks for run_app's SIGTERM handler


def _watch(fd: int) -> None:
    # the raw descriptor, not sys.stdin: a daemon thread blocked inside a buffered reader holds its lock, and the
    # interpreter aborts at exit when it cannot take that lock
    try:
        while os.read(fd, 1 << 16):
            pass
    except OSError:
        pass
    if os.name == "nt":
        _thread.interrupt_main()  # KeyboardInterrupt in the main thread: run_app's clean shutdown
        return
    # run_app's handler (the same clean shutdown) is in place only while the app runs. Without it SIGTERM's default
    # action kills the process: before run_app installs it (still starting) wait for it; after run_app removed it
    # (already shut down, e.g. by the supervisor's own SIGTERM) raise nothing: the process is exiting, and this daemon
    # thread ends with it.
    while signal.getsignal(signal.SIGTERM) == signal.SIG_DFL:
        time.sleep(_POLL_S)
    signal.raise_signal(signal.SIGTERM)


def stop_with_parent() -> None:
    if os.environ.get(STOP_WITH_PARENT) == "1" and sys.stdin is not None:
        threading.Thread(target=_watch, args=(sys.stdin.fileno(),), name="parent-watch", daemon=True).start()
