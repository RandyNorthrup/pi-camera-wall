"""Starts the wall, and starts it again whenever it fails: nobody looks after a TV on a wall.

The wall runs in a process of its own. This one only watches it: whether it is
there, whether it still moves, and whether it needs more and more memory.
"""

import logging
import multiprocessing
import os
import signal
import socket
import threading
import time

log = logging.getLogger("camera_wall.watch")

FROZEN = 40.0           # seconds without a sign of life
SHARE = 0.6             # of the memory of this computer that the wall may take
FIRST, LONGEST = 2.0, 60.0
NEVER = 3               # failures in a row, right at the start, until it gives up


def memory(pid):
    """The share of the memory that a process takes. 0 where nobody can say that."""
    try:
        with open(f"/proc/{pid}/statm", encoding="ascii") as file:
            pages = int(file.read().split()[1])
        return pages / os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, IndexError, AttributeError):
        return 0.0


def watch(target, over, *, line=None, frozen=FROZEN, first=FIRST):
    """Run ``target(pulse, line)`` in a process until it ends by itself or ``over`` is set. Returns the exit code.

    ``line`` leads to the home screen that still has the display. Only the first process needs it.
    """
    context, fails, never = multiprocessing.get_context("spawn"), 0, 0
    while True:
        pulse = context.Value("d", time.monotonic(), lock=False)
        began = time.monotonic()
        child = context.Process(target=target, args=(pulse, line), name="wall")
        child.start()
        if line is not None:
            line.close()
            line = None
        while child.is_alive() and not over.wait(0.5):
            if time.monotonic() - pulse.value > frozen:
                log.error("the wall does not move any more")
                child.kill()
            elif memory(child.pid) > SHARE:
                log.error("the wall takes too much memory")
                child.terminate()
                child.join(8)
                child.kill()
        if over.is_set():
            child.terminate()
            child.join(8)
            if child.is_alive():
                child.kill()
            return 0
        child.join()
        if child.exitcode == 0:
            return 0
        seconds = time.monotonic() - began
        never = never + 1 if seconds < 10 and never == fails else 0
        if never >= NEVER:
            log.error("the wall cannot start here")
            return 1
        fails = 0 if seconds > 600 else fails + 1
        wait = min(LONGEST, first * 2 ** max(0, fails - 1))
        log.warning("the wall has ended with %s. It starts again in %.0f s", child.exitcode, wait)
        if over.wait(wait):
            return 0


def wall(pulse, line):
    """The only place that loads the program itself, so that the watching process stays small.

    It cannot be in ``__main__``: the new process would not find it there.
    """
    from .app import main
    main(pulse, line)


def start():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    over = threading.Event()
    for sign in signal.SIGINT, signal.SIGTERM:
        signal.signal(sign, lambda *_: over.set())
    number = os.environ.pop("PI_HOME_DISPLAY", "")
    return watch(wall, over, line=socket.socket(fileno=int(number)) if number.isdecimal() else None)
