"""The program behind the wall: display, setup page and cameras together."""

import contextlib
import logging
import os
import signal
import sys
import threading
import time

# Raspberry Pi OS Lite has no desktop. SDL then draws straight to the display.
if sys.platform == "linux" and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    os.environ.setdefault("SDL_VIDEODRIVER", "kmsdrm")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")  # there is no sound

import pygame

from .draw import Pen
from .keeper import ABANDONED, Keeper
from .network import PORT
from .seal import Door
from .server import Actions, Page
from .settings import Settings
from .wall import Wall

log = logging.getLogger("camera_wall")

SMOOTH, CALM = 60, 30   # looks for something new per second: with one large camera, and with many
SLOW = 0.12             # seconds for one picture of the display that are too much
AGAIN = 75              # exit code: start this program again


def take_display(line):
    """Pi Home shows a picture of its own while this program loads. Ask it for the display, and wait until that is free."""
    if line is not None:
        with contextlib.suppress(OSError), line:
            line.settimeout(5)
            line.send(b".")
            line.recv(1)


def run(over, alive=lambda: None, *, line=None, port=PORT, host="", hidden=False):
    """Until ``over`` is set, or somebody goes back to the home screen. Returns the exit code."""
    home = bool(os.environ.get("PI_HOME"))      # a home screen has started this, and waits for its end
    settings, door = Settings(), Door()
    door.always = not settings.ready
    take_display(line)
    keeper = Keeper(settings)
    wall = Wall(settings, keeper, door, home=home, pen=Pen(hidden=hidden))
    page = Page(door, Actions(settings, keeper, over.set if home else None), port, host)
    log.info("the display has %d x %d pixels", *wall.pen.size)
    clock, slow = pygame.time.Clock(), 0.0
    try:
        while not over.is_set() and not wall.leave:
            alive()
            dt = min(0.1, clock.tick(SMOOTH if wall.big else CALM) / 1000)
            began = time.perf_counter()
            if wall.frame(dt, pygame.event.get()):
                wall.pen.finish()
                slow += (time.perf_counter() - began - slow) * 0.05
                wall.slow = slow > SLOW
            if keeper.abandoned >= ABANDONED:
                log.error("too many videos hang. Everything starts again")
                return AGAIN
    finally:
        page.close()
        keeper.close()
        wall.close()
    return 0


def main(pulse=None, line=None):
    """``pulse``: a shared number that tells the watchdog when this has been alive. ``line``: to the home screen."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    over = threading.Event()
    for sign in signal.SIGINT, signal.SIGTERM:
        signal.signal(sign, lambda *_: over.set())

    def alive():
        if pulse is not None:
            pulse.value = time.monotonic()

    alive()
    host, _, port = os.environ.get("CAMERA_WALL_LISTEN", "").rpartition(":")    # for tests: ADDRESS:PORT of the setup page
    code = run(over, alive, line=line, host=host, port=int(port or PORT))
    logging.shutdown()
    os._exit(code)  # threads that wait for a camera have nothing to clean up
