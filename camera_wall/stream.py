"""One video of one camera: connects, decodes, and connects again for as long as it takes.

Every stream has a thread of its own. Nothing that happens to one of them can
stop another one or the display: each wait has an end, and ``Stream.stuck`` says
if a thread hangs nevertheless.
"""

import logging
import random
import threading
import time

import av

from . import trust
from .decoder import Chip, Decoder, plain

log = logging.getLogger(__name__)

av.logging.set_level(None if av.logging.get_level() is None else av.logging.PANIC)     # its messages contain addresses and keys

OPEN, READ = 12.0, 12.0     # seconds until a console that says nothing counts as gone
FIRST, LONGEST = 1.0, 60.0  # pauses between attempts
STEADY = 20.0               # seconds of pictures after which the next pause is short again
STALE = 5.0                 # seconds without a new picture until the old one no longer counts
WAKING = 2.5                # seconds that the decoder may take after somebody has not looked for a while
STUCK = 45.0                # seconds without a sign of life until a thread counts as hung
BEHIND = 1.5                # seconds that the decoder may be late until it skips to the next complete picture
KEPT = 12 << 20, 900        # most bytes and packets that are kept of a stream that nobody sees
OPTIONS = {
    "rtsp_transport": "tcp", "allowed_media_types": "video",
    "analyzeduration": "500000", "fpsprobesize": "0", "probesize": "1000000", "max_delay": "300000",
}


class Refused(Exception):
    """The console has no such video, or does not want to show it."""


class Large(Exception):
    """More pixels than this computer can show."""


class Stream(threading.Thread):
    """``frame`` is the newest picture. ``visible`` says whether anybody sees it: if not, it only stays connected."""

    def __init__(self, source, *, visible=False, largest=1 << 30, widest=1 << 14, told=lambda kind: None, chip=None):
        """``source()`` returns (address for the decoder, something with ``close`` and ``error``, or None).

        ``told`` hears "refused", "large" and "changed", in this thread.
        """
        super().__init__(daemon=True, name="stream")
        self.source, self.told, self.largest, self.widest, self.chip = source, told, largest, widest, chip
        self._visible, self._woken = visible, time.monotonic()
        self.frame, self.count = None, 0
        self.size, self.codec = (0, 0), ""
        self.last = None            # when the newest picture has come
        self.late = 0               # how often the decoder has been too slow
        self.work = 0.0             # seconds that decoding has taken so far
        self.trouble = ""           # "", "away", "refused", "large" or "changed"
        self.found = ""             # the new certificate, if it has changed
        self._alive, self._over = time.monotonic(), threading.Event()

    # -- how it is ------------------------------------------------------------------------
    @property
    def live(self):
        return self.last is not None and time.monotonic() - self.last < STALE

    @property
    def visible(self):
        return self._visible

    @visible.setter
    def visible(self, yes):
        if yes and not self._visible:
            self._woken = time.monotonic()
        self._visible = yes

    @property
    def waking(self):
        """Somebody looks again, and the newest picture will be there in a moment."""
        return not self.trouble and time.monotonic() - self._woken < WAKING

    @property
    def stuck(self):
        return self.is_alive() and not self._over.is_set() and time.monotonic() - self._alive > STUCK

    def close(self):
        """It ends at the next chance. Nobody has to wait for that."""
        self._over.set()

    # -- the thread -----------------------------------------------------------------------
    def run(self):
        fails = 0
        while not self._over.is_set():
            self._alive = began = time.monotonic()
            pictures, trouble = self.count, "away"
            way = None
            try:
                address, way = self.source()
                self._watch(address)
            except Large:
                trouble = "large"
            except (Refused, av.error.HTTPNotFoundError, av.error.HTTPUnauthorizedError, av.error.HTTPForbiddenError):
                trouble = "refused"
            except (av.error.FFmpegError, OSError, ValueError, IndexError) as error:
                log.debug("a stream has ended: %s", type(error).__name__)
            except MemoryError:
                log.error("no memory for a stream")
            finally:
                if way is not None:
                    if isinstance(way.error, trust.Changed):
                        trouble, self.found = "changed", way.error.found
                    way.close()
            if self._over.is_set():
                break
            self.trouble = trouble
            if trouble != "away":
                self.told(trouble)
            fails = 0 if self.count > pictures and time.monotonic() - began > STEADY else fails + 1
            self._pause(min(LONGEST, FIRST * 2 ** (fails - 1)) * random.uniform(0.8, 1.2) if fails else FIRST)  # noqa: S311
        self.frame = None

    def _pause(self, seconds):
        until = time.monotonic() + seconds
        while not self._over.is_set() and time.monotonic() < until:
            self._alive = time.monotonic()
            self._over.wait(min(5.0, max(0.05, until - time.monotonic())))

    def _watch(self, address):
        with av.open(address, options=OPTIONS, timeout=(OPEN, READ)) as container:
            self._alive = time.monotonic()
            if not container.streams.video:
                raise Refused
            video = container.streams.video[0]
            decoder = None
            kept, size, best, skip = [], 0, None, True
            try:
                for packet in container.demux(video):
                    self._alive = now = time.monotonic()
                    if self._over.is_set():
                        return
                    if packet.size == 0:
                        continue
                    if not self.visible:
                        # Keep everything since the last complete picture, to be there at once when somebody looks.
                        if decoder is not None:
                            decoder.close()
                            decoder = None
                        if packet.is_keyframe or size > KEPT[0] or len(kept) > KEPT[1]:
                            kept, size = [], 0
                        if packet.is_keyframe or kept:
                            kept.append(packet)
                            size += packet.size
                        self.trouble, best = "", None
                        continue
                    if decoder is None:
                        self._check(video)
                        decoder, skip = Decoder(video, chip=self.chip), True
                        self.codec = decoder.name
                        for old in kept:
                            skip = skip and not old.is_keyframe
                            if not skip:
                                self._decode(decoder, old)
                        kept, size = [], 0
                        now = time.monotonic()
                    # How late this packet is, compared with the quickest one. The clocks of both sides differ a little.
                    if packet.dts is not None:
                        ahead = now - float(packet.dts * packet.time_base)
                        best = ahead if best is None or ahead < best else best + 0.0005
                        if ahead - best > BEHIND and not skip:
                            skip, best = True, None
                            self.late += 1
                    if skip and not packet.is_keyframe:
                        continue
                    skip = False
                    self._decode(decoder, packet)
            finally:
                if decoder is not None:
                    decoder.close()

    def _check(self, video):
        width, height = video.codec_context.width, video.codec_context.height
        if width * height > self.largest or max(width, height) > self.widest:
            raise Large

    def _decode(self, decoder, packet):
        began = time.thread_time()
        pictures = decoder.decode(packet)
        self.work += time.thread_time() - began
        for picture in pictures:
            if picture.width * picture.height > self.largest or max(picture.width, picture.height) > self.widest:
                raise Large
            self.frame = plain(picture)
            self.size, self.last, self.trouble = (picture.width, picture.height), time.monotonic(), ""
            self.count += 1
        self._alive = time.monotonic()


def give_up_on_the_chip():
    """A decoder hangs in the video chip. From now on everything goes without it."""
    Chip.broken = True
