"""Measures how many videos of which size this computer shows at the same time. It needs no console and no network.

    python3 -u scripts/bench.py                  decoding only, about five minutes
    python3 -u scripts/bench.py --display        with drawing. The display has to be free: stop what else uses it first
    python3 -u scripts/bench.py --quick          one rate, short measurements

The videos are test pictures with noise, at the sizes and about the bit rates of
UniFi cameras. They go through the decoder and the drawing code of the wall, in
real time. What is missing is the way from the console: the encrypted connection
takes some more of the processor.
"""

import argparse
from fractions import Fraction
import io
import os
from pathlib import Path
import platform
import sys
import threading
import time

os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import av
import numpy as np

from camera_wall import layout
from camera_wall.decoder import DEVICE, Chip, Decoder, plain

SIZES = {"low": (640, 360, 500_000), "medium": (1280, 720, 2_000_000), "high": (1920, 1080, 6_000_000)}
COUNTS = (1, 2, 3, 4, 6, 9, 12, 16)
LATE = 0.4          # seconds behind real time that still count as in time


def clip(width, height, bits, rate, seconds=2):
    """A loop of a moving, noisy picture as a file in memory, encoded like that of a camera."""
    rng = np.random.default_rng(1)
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    ground = 90 + 60 * np.sin(x / 37) * np.sin(y / 23) + 40 * (y / height)
    noise = [rng.normal(0, 3, (height, width)).astype(np.float32) for _ in range(4)]
    file = io.BytesIO()
    with av.open(file, "w", format="mpegts") as out:
        video = out.add_stream("libx264", rate=rate)
        video.width, video.height, video.pix_fmt, video.bit_rate = width, height, "yuv420p", bits
        video.codec_context.gop_size = seconds * rate
        video.codec_context.time_base = Fraction(1, rate)
        # Presets from "superfast" on have the filter against blocks and the arithmetic coding of real cameras.
        video.options = {"preset": "superfast", "profile": "main", "x264-params": "bframes=0:scenecut=0:repeat-headers=1"}
        for number in range(seconds * rate):
            light = ground + noise[number % 4]
            left = int((0.5 + 0.4 * np.sin(2 * np.pi * number / (seconds * rate))) * width * 0.8)
            light[height // 3:height * 3 // 4, left:left + width // 10] = 210
            planes = np.full((height * 3 // 2, width), 128, np.uint8)
            planes[:height] = np.clip(light, 16, 235)
            frame = av.VideoFrame.from_ndarray(planes, format="yuv420p")
            frame.pts = number
            out.mux(video.encode(frame))
        out.mux(video.encode(None))
    return file.getvalue()


class Camera(threading.Thread):
    """Decodes a clip again and again, at the speed of a camera."""

    def __init__(self, data, rate, chip, start, over):
        super().__init__(daemon=True)
        self.data, self.rate, self.chip, self.start_at, self.over = data, rate, chip, start, over
        self.frame, self.count, self.sent, self.late, self.used, self.kind, self.error = None, 0, 0, 0.0, None, "", ""

    def run(self):
        decoder = None
        try:
            with av.open(io.BytesIO(self.data), format="mpegts") as file:
                video = file.streams.video[0]
                packets = [packet for packet in file.demux(video) if packet.size]
                decoder = Decoder(video, chip=self.chip)
                self.used, step = decoder.chip, round(1 / self.rate / video.time_base)
                while not self.over.is_set():
                    packet = packets[self.sent % len(packets)]
                    due = self.start_at + self.sent / self.rate
                    if (wait := due - time.monotonic()) > 0 and self.over.wait(wait):
                        break
                    packet.pts = packet.dts = self.sent * step
                    for picture in decoder.decode(packet):
                        self.frame, self.kind = plain(picture), picture.format.name
                        self.count += 1
                    self.sent += 1
                    self.late = time.monotonic() - due
        except (av.error.FFmpegError, ValueError, OSError, MemoryError) as error:
            self.error = type(error).__name__
        finally:
            if decoder is not None:
                decoder.close()


def memory():
    """MB that this program has in memory, or 0 if the system does not say so."""
    try:
        with open("/proc/self/statm", encoding="ascii") as file:
            return int(file.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") >> 20
    except (OSError, AttributeError):
        return 0


def measure(data, rate, count, chip, seconds, pen=None):
    """(whether it works, a line about it)"""
    over, start = threading.Event(), time.monotonic() + 0.5
    cameras = [Camera(data, rate, chip, start + number / count / rate, over) for number in range(count)]
    for camera in cameras:
        camera.start()
    videos, seen, drawn, upload, boxes = [], [-1] * count, 0, 0.0, layout.even(count, 1280, 720)
    if pen:
        from camera_wall.draw import Video

        videos = [Video(pen) for _ in cameras]
    time.sleep(max(0.0, start - time.monotonic()))
    began, busy, worst = time.monotonic(), time.process_time(), 0.0
    while (now := time.monotonic()) < began + seconds:
        if now > began + seconds / 2:
            worst = max(worst, max(camera.late for camera in cameras))
        if pen is None:
            time.sleep(0.05)
        else:
            pen.begin((0, 0, 0))
            for number, (camera, box) in enumerate(zip(cameras, boxes, strict=True)):
                if camera.count != seen[number] and camera.frame is not None:
                    seen[number], before = camera.count, time.perf_counter()
                    videos[number].take(camera.frame)
                    upload += time.perf_counter() - before
                pen.video(videos[number], box.x, box.y, box.w, box.h)
            pen.finish()
            drawn += 1
        if any(camera.error for camera in cameras) or worst > 3:
            break
    lasted, busy = time.monotonic() - began, time.process_time() - busy
    share = busy / lasted / (os.cpu_count() or 1)
    pictures = sum(camera.count for camera in cameras) / lasted / count
    over.set()
    errors = {camera.error for camera in cameras if camera.error}
    for camera in cameras:
        camera.join(5)
    for video in videos:
        video.close()
    if chip and not all(camera.used for camera in cameras):
        return False, "the video chip does not take it"
    if errors:
        return False, f"it ends with {', '.join(errors)}"
    good = worst < LATE and pictures > rate * 0.85 and (pen is None or drawn / lasted > min(rate, 25) * 0.9)
    line = f"{pictures:5.1f} pictures/s each, {worst * 1000:5.0f} ms late, processor {share:4.0%}, {memory():4d} MB, {cameras[0].kind}"
    if pen:
        line += f", drawn {drawn / lasted:4.1f} times/s, {1000 * upload / max(1, sum(camera.count for camera in cameras)):4.1f} ms to the graphics chip"
    return good, line


def machine():
    try:
        model = Path("/proc/device-tree/model").read_text(encoding="utf-8").strip("\0 \n")
    except OSError:
        model = platform.machine()
    print(f"{model}, {os.cpu_count()} cores, {platform.platform()}, Python {platform.python_version()}, PyAV {av.__version__}, "
          f"libavcodec {'.'.join(map(str, av.library_versions['libavcodec']))}")
    print(f"video chip: h264_v4l2m2m {'is' if 'h264_v4l2m2m' in av.codecs_available else 'is not'} in libavcodec, {DEVICE} {'exists' if DEVICE.exists() else 'does not exist'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--display", action="store_true", help="draw the videos, too")
    parser.add_argument("--hidden", action="store_true", help="draw them without a window")
    parser.add_argument("--quick", action="store_true", help="30 pictures per second only, three seconds each")
    parser.add_argument("--rates", type=int, nargs="+", default=[15, 30], help="pictures per second")
    parser.add_argument("--sizes", nargs="+", choices=SIZES, default=list(SIZES))
    parser.add_argument("--most", type=int, default=16, help="videos at the same time")
    parser.add_argument("--seconds", type=float, default=6, help="for each measurement")
    options = parser.parse_args()
    if options.quick:
        options.rates, options.seconds = [30], 3
    machine()
    pen = None
    if options.display or options.hidden:
        from camera_wall.draw import Pen
        from camera_wall.gl import RENDERER

        pen = Pen(hidden=options.hidden)
        print(f"display: {pen.size[0]} x {pen.size[1]}, {pen.gl.glGetString(RENDERER).decode(errors='replace')}")
    ways = [("processor", False), ("video chip", True)] if Chip.there() else [("processor", False)]
    results = []
    for size in options.sizes:
        width, height, bits = SIZES[size]
        for rate in options.rates:
            data = clip(width, height, bits, rate)
            print(f"\n{size}: {width} x {height}, {rate} pictures/s, {len(data) * 8 / 2 / 1e6:.1f} Mbit/s", flush=True)
            for name, chip in ways:
                best = 0
                for count in (count for count in COUNTS if count <= options.most):
                    good, line = measure(data, rate, count, chip, options.seconds, pen)
                    print(f"  {name:10} {count:2d} videos: {'ok  ' if good else 'NO  '} {line}", flush=True)
                    if not good:
                        break
                    best = count
                results.append((size, rate, name, best))
    print("\nVideos at the same time in real time:")
    for size, rate, name, best in results:
        print(f"  {size:6} {rate:2d} pictures/s  {name:10}  {best}{' or more' if best == max(count for count in COUNTS if count <= options.most) else ''}")
    if pen:
        pen.close()


if __name__ == "__main__":
    main()
