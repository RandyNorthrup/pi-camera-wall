"""Turns the packets of a camera into pictures.

The video chip of older Raspberry Pis is left alone on purpose. It does decode,
but its pictures lie in memory that is slow to read: on a Pi 3B+ the display then
got 16 new pictures of 1080p in a second, and 55 with the processor.
"""

import os

import av

LARGE = 1280 * 720                      # pixels of a picture from which on several threads share the work
FORMATS = {"yuv420p", "yuvj420p", "nv12"}


class Decoder:
    """``decode`` takes a packet and returns pictures."""

    def __init__(self, stream):
        source = stream.codec_context
        self.name = source.name
        self._context = context = av.CodecContext.create(self.name, "r")
        context.extradata = source.extradata
        context.width, context.height = source.width, source.height
        if source.pix_fmt:
            context.pix_fmt = source.pix_fmt
        # One thread for a small picture: with many cameras, every one has its own already.
        context.thread_count = 1 if source.width * source.height < LARGE else min(4, os.cpu_count() or 1)
        context.thread_type = "AUTO" if context.thread_count > 1 else "SLICE"
        # Pictures that no other one builds on do without the filter against blocks. Nobody sees that.
        context.options = {"skip_loop_filter": "noref"}

    def decode(self, packet):
        try:
            return self._context.decode(packet)
        except av.error.InvalidDataError:
            return []  # a part is missing. The next complete picture is fine again


def plain(frame):
    """The same picture in a format that the graphics chip gets as it is."""
    return frame if frame.format.name in FORMATS else frame.reformat(format="yuv420p")
