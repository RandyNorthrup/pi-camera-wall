"""Turns the packets of a camera into pictures, with the video chip where that is better."""

import logging
import os
from pathlib import Path

import av

log = logging.getLogger(__name__)

HARDWARE = {"h264": "h264_v4l2m2m"}     # what the video chip of a Raspberry Pi up to 4 understands. The one of a Pi 5 has no H.264
DEVICE = Path("/dev/video10")           # its decoder
WORTH = 1280 * 720                      # pixels of a picture from which on the chip is used. Small ones are cheaper without it
CHIP = 1920 * 1088                      # the largest picture that the chip takes
CHIPS = 2                               # streams that it decodes at the same time
FORMATS = {"yuv420p", "yuvj420p", "nv12"}


class Chip:
    """The video chip is shared by all streams."""

    broken, used = False, 0

    @classmethod
    def there(cls):
        return not cls.broken and "h264_v4l2m2m" in av.codecs_available and DEVICE.exists()


class Decoder:
    """``decode`` takes a packet and returns pictures. ``close`` gives the video chip back."""

    def __init__(self, stream, *, chip=None):
        """``chip``: True and False decide where, None leaves it to the size of the pictures."""
        source = stream.codec_context
        self.name, self.width, self.height = source.name, source.width, source.height
        size = self.width * self.height
        name = HARDWARE.get(self.name)
        if chip is None:
            chip = WORTH <= size <= CHIP and Chip.used < CHIPS
        self.chip = bool(chip and name and Chip.there())
        self._context = None
        if self.chip:
            Chip.used += 1
            try:
                self._context = self._open(name, source, 1)
            except (av.error.FFmpegError, ValueError) as error:
                log.warning("the video chip does not work: %s", type(error).__name__)
                Chip.broken = True
                self._release()
        if self._context is None:
            # One thread for a small picture: with many cameras, every one has its own already.
            self._context = self._open(self.name, source, 1 if size < WORTH else min(4, os.cpu_count() or 1))

    @staticmethod
    def _open(name, source, threads):
        context = av.CodecContext.create(name, "r")
        context.extradata = source.extradata
        context.width, context.height = source.width, source.height
        if source.pix_fmt:
            context.pix_fmt = source.pix_fmt
        context.thread_count = threads
        context.thread_type = "AUTO" if threads > 1 else "SLICE"
        if name in HARDWARE.values():
            context.open()
        else:
            # Pictures that no other one builds on do without the filter against blocks. Nobody sees that.
            context.options = {"skip_loop_filter": "noref"}
        return context

    def decode(self, packet):
        try:
            return self._context.decode(packet)
        except av.error.InvalidDataError:
            return []  # a part is missing. The next complete picture is fine again

    def _release(self):
        if self.chip:
            self.chip = False
            Chip.used -= 1

    def close(self):
        self._release()
        self._context = None


def plain(frame):
    """The same picture in a format that the graphics chip gets as it is."""
    return frame if frame.format.name in FORMATS else frame.reformat(format="yuv420p")
