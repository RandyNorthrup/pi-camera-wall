"""Looks after all cameras: asks the console, keeps the videos connected, and finds out how much this computer manages."""

import logging
import os
import re
import threading
import time

from . import trust
from .layout import STEPS
from .protect import QUALITIES, Console, Trouble
from .settings import split_link
from .stream import Stream, give_up_on_the_chip
from .tunnel import Tunnel

log = logging.getLogger(__name__)

LOOK = 60.0             # seconds until the console is asked again
FIRST, LONGEST = 2.0, 60.0
WIDE = 700              # pixels of the display from which on a tile gets the better video
TIGHT, SETTLE = 8.0, 12.0  # seconds of too much work until something changes, and until that is judged
FULL = 0.85             # share of the processor that counts as too much
SPREAD = 0.15           # seconds between the starts of two videos
ABANDONED = 3           # hung threads until the whole program had better start again


def limits(model=None):
    """(most pixels of a video, its longest side) for this computer."""
    if model is None:
        try:
            with open("/proc/device-tree/model", encoding="utf-8") as file:
                model = file.read()
        except OSError:
            model = ""
    match = re.search(r"Raspberry Pi (\d)", model)
    if not match and "Zero" not in model:
        return 1 << 30, 1 << 14
    if match and int(match[1]) >= 5:
        return 3840 * 2160, 4096
    return 1920 * 1088, 2048 if not match or int(match[1]) < 4 else 4096


class View:
    """A camera on the wall, with up to three videos of it."""

    def __init__(self, camera):
        self.id, self.name, self.link, self.pin = camera.id, camera.name, camera.link, camera.pin
        self.online, self.ways, self.streams = True, {}, {}      # ways: {quality: (port, path)}
        self.cap = QUALITIES[-1]        # the best quality that works here
        self.steady, self.now = "low", None

    def nearest(self, quality):
        """What there is instead, if there is no such quality."""
        if self.link:
            return "low"
        at = min(QUALITIES.index(quality), QUALITIES.index(self.cap))
        for option in (*reversed(QUALITIES[:at + 1]), *QUALITIES[at + 1:]):
            if option in self.ways:
                return option
        return QUALITIES[at]

    @property
    def stream(self):
        """The video to look at: the wanted one, or else whatever has a picture."""
        wanted = self.streams.get(self.nearest(self.now or self.steady))
        if wanted is not None and wanted.live:
            return wanted
        with_picture = [stream for stream in self.streams.values() if stream.last is not None]
        return max(with_picture, key=lambda stream: stream.last, default=wanted)

    def close(self):
        for stream in self.streams.values():
            stream.close()
        self.streams = {}


class Keeper:
    def __init__(self, settings, *, largest=None):
        self.settings, (self.largest, self.widest) = settings, largest or limits()
        self.views, self.trouble, self.found = [], "", ""   # trouble: the kind of a Trouble. found: a new certificate
        self.video_trouble = ""             # the new certificate of the port with the videos
        self.version = ""
        self.called = None                  # (camera, "ring" or "person", when)
        self.pointed = None                 # the camera that somebody at the setup page wants to see
        self._guest = None                  # its settings, if it does not belong to the wall
        self.share, self.abandoned = 0.0, 0
        self._over, self._ask = threading.Event(), threading.Event()
        self._started = self._refreshed = 0.0
        self._judged, self._tight, self._late = (time.monotonic(), time.process_time()), 0.0, 0
        self._settle = time.monotonic() + SETTLE
        self._lock = threading.Lock()
        self._threads = [threading.Thread(target=target, daemon=True, name=target.__name__) for target in (self._console, self._events)]
        for thread in self._threads:
            thread.start()

    def close(self):
        self._over.set()
        self._ask.set()
        for view in self.views:
            view.close()

    def refresh(self):
        """The settings have changed, or a way to a video is no longer good."""
        self._ask.set()

    # -- the console, in a thread of its own -----------------------------------------------------
    def _place(self):
        place = self.settings.console
        return place and Console(place.host, place.port, place.pin, place.key)

    def _console(self):
        fails = 0
        while not self._over.is_set():
            self._ask.clear()
            console = self._place()
            if console is None:
                self.trouble, wait = "", LOOK
            else:
                try:
                    self._visit(console)
                    self.trouble, fails, wait = "", 0, LOOK
                except Trouble as trouble:
                    self.found = trouble.found
                    self.trouble, fails = trouble.kind, fails + 1
                    wait = min(LONGEST, FIRST * 2 ** (fails - 1))
                except Exception:
                    log.exception("asking the console went wrong")
                    fails, wait = fails + 1, LONGEST
            self._ask.wait(wait)
            self._over.wait(1.0)  # many wishes at once are one

    def _visit(self, console):
        if not self.version:
            self.version = console.version()
        found = console.cameras()
        self.settings.meet_cameras(found)
        online = {camera.id: camera.online for camera in found}
        first = None
        for view in list(self.views):
            if view.link:
                continue
            view.online = online.get(view.id, False)
            if view.online and not view.ways:
                try:
                    view.ways = console.links(view.id)
                except Trouble as trouble:
                    if trouble.kind in ("key", "changed", "away"):
                        raise
                    first = first or trouble  # the other cameras may be fine
        if first:
            raise first

    def _events(self):
        fails = 0
        while not self._over.is_set():
            console, wanted = self._place(), self.settings.look["attention"]
            if console is None or wanted == "off":
                self._over.wait(2.0)
                continue
            began, over = time.monotonic(), _Until(self._over, lambda wanted=wanted: self.settings.look["attention"] != wanted)
            try:
                console.events(over, self._told)
            except Trouble as trouble:
                log.debug("no news about doorbells: %s", trouble)
            except Exception:
                log.exception("listening for doorbells went wrong")
            fails = 0 if time.monotonic() - began > LOOK else fails + 1
            self._over.wait(min(LONGEST, FIRST * 2 ** fails))

    def _told(self, camera, kind):
        if kind == "ring" or self.settings.look["attention"] == "person":
            self.called = camera, kind, time.monotonic()

    # -- the videos, from the thread of the display ------------------------------------------------
    def point(self, number):
        """Show on the TV which camera this is. Returns whether there is one."""
        camera = next((camera for camera in list(self.settings.cameras) if camera.id == number), None)
        if camera is not None:
            self._guest = None if camera.on else camera
            self.pointed = number
        return camera is not None

    @property
    def guest(self):
        return self._guest and next((view for view in self.views if view.id == self._guest.id), None)

    @guest.setter
    def guest(self, nobody):
        self._guest = nobody

    def _sync(self):
        guest = self._guest
        if guest is not None and guest.on:
            guest = self._guest = None
        shown = self.settings.shown + ([guest] if guest else [])
        if [(view.id, view.link) for view in self.views] != [(camera.id, camera.link) for camera in shown]:
            known = {(view.id, view.link): view for view in self.views}
            self.views = [known.pop((camera.id, camera.link), None) or View(camera) for camera in shown]
            for view in known.values():
                view.close()
            self._settle = time.monotonic() + SETTLE
            self.refresh()
        for view, camera in zip(self.views, shown, strict=False):
            view.name = camera.name

    def show(self, seen):
        """``seen``: {id: (pixels of its tile, whether it is the large one)} of the cameras on the display."""
        self._sync()
        now = time.monotonic()
        for view in self.views:
            pixels, large = seen.get(view.id, (0, False))
            if pixels and not large:
                view.steady = "medium" if pixels > WIDE and self.settings.fine else "low"
            view.now = None if not pixels else "high" if large else view.steady
            wanted = {view.nearest(view.steady)} | ({view.nearest(view.now)} if view.now else set())
            ready = view.link or (view.online and view.ways)
            for quality in wanted:
                stream = view.streams.get(quality)
                if stream is not None and stream.stuck:
                    log.error("a video hangs, and gets a new thread")
                    if stream.codec.endswith("m2m"):
                        give_up_on_the_chip()
                    stream.close()
                    self.abandoned += 1
                    stream = None
                    del view.streams[quality]
                if stream is None and ready and now - self._started > SPREAD:
                    self._started = now
                    view.streams[quality] = self._stream(view, quality)
            best = view.stream
            for quality, stream in list(view.streams.items()):
                needed = quality in wanted
                stream.visible = bool(view.now) and (quality == view.nearest(view.now) or stream is best)
                if not needed and (best is None or best is not stream or not ready):
                    stream.close()
                    del view.streams[quality]

    def _stream(self, view, quality):
        def source():
            if view.link:
                scheme, host, port, path = split_link(view.link)
                if scheme == "rtsp":
                    return view.link.strip(), None
                pin = view.pin
            else:
                place = self.settings.console
                if place is None or quality not in view.ways:
                    raise OSError("no way to this video")
                host, (port, path), pin = place.host, view.ways[quality], place.video_pin or place.pin
            tunnel = Tunnel(host, port, path, pin)
            return tunnel.address, tunnel

        def told(kind):
            if kind == "large" and quality != "low":
                view.cap = QUALITIES[QUALITIES.index(quality) - 1]
            elif kind == "refused" and not view.link:
                view.ways = {}
                self.refresh()
            elif kind == "changed" and not view.link:
                self.video_trouble = stream.found
                self.refresh()

        stream = Stream(source, visible=True, largest=self.largest, widest=self.widest, told=told)
        stream.start()
        return stream

    # -- how much is too much ---------------------------------------------------------------------
    def judge(self, tiles, large=None, slow=False):
        """Call it often. ``tiles`` cameras are on the display. If that is too much, the next pages have fewer."""
        now, used = time.monotonic(), time.process_time()
        seconds = now - self._judged[0]
        if seconds < 2.0:
            return
        self.share = (used - self._judged[1]) / seconds / (os.cpu_count() or 1)
        self._judged = now, used
        late = sum(stream.late for view in self.views for stream in view.streams.values())
        fresh, self._late = late - self._late, late
        if now < self._settle:
            return
        tight = self.share > FULL or slow or (fresh > 0 and self.share > 0.5)
        self._tight = self._tight + seconds if tight else max(0.0, self._tight - seconds / 2)
        if self._tight >= TIGHT:
            self._tight, self._settle = 0.0, now + SETTLE
            self._ease(tiles, large)

    def _ease(self, tiles, large):
        settings = self.settings
        if large is not None:
            at = QUALITIES.index(large.nearest("high"))
            if at > 0:
                large.cap = QUALITIES[at - 1]
                log.info("the large picture gets a smaller video")
            return
        with settings.lock:
            if settings.fine and any(view.now == "medium" for view in self.views):
                settings.fine = False
            elif settings.fit == 1:
                return
            else:
                settings.fit = next((step for step in STEPS if step < tiles), 1)
            settings.save()
        log.info("too much work. From now on %d cameras on a page, %s pictures", settings.fit or tiles, "better" if settings.fine else "small")

    @property
    def most(self):
        """Cameras on one page."""
        return self.settings.fit or STEPS[0]


class _Until:
    """An event that is also set when something has changed."""

    def __init__(self, event, changed):
        self.event, self.changed = event, changed

    def is_set(self):
        return self.event.is_set() or self.changed()


def meet_videos(host, ways):
    """The certificate of the port that the videos come from, or "" if it does not answer."""
    for port, _ in ways.values():
        try:
            return trust.meet(host, port)
        except OSError:
            return ""
    return ""
