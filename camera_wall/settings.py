"""What the wall remembers, in one file that only its owner can read.

It holds the key of the console and the ways to the videos. Both leave this
program only towards the console. The setup page can replace them, but not read
them.
"""

from dataclasses import asdict, dataclass, fields
import json
import logging
import os
from pathlib import Path
import re
import secrets
import threading
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

FILE = Path.home() / ".camera_wall.json"
LOOK = {                # name: (what is possible, what it is at first)
    "layout": (("even", "large"), "even"),
    "names": ((True, False), True),
    "turn": ((10, 15, 30, 60), 15),                 # seconds that a page stays
    "attention": (("off", "ring", "person"), "off"),  # what makes a camera large by itself
    "stay": ((10, 20, 30, 60), 20),                 # seconds that it stays large then
}
PIN = re.compile(r"[0-9a-f]{64}|authority")
MOST = 64               # cameras
COPY = re.compile(r"[0-9a-f]{8}")       # how earlier versions called a file that they were writing


@dataclass
class Place:
    """A console."""
    host: str
    port: int
    pin: str            # of its web page and interface
    key: str
    name: str = ""
    video_pin: str = ""  # of the port with the videos. It is usually the same certificate


@dataclass
class Camera:
    id: str
    name: str
    on: bool = True
    link: str = ""      # of a camera that has been added by hand
    pin: str = ""


def _read(kind, data):
    """Turn a dictionary into a dataclass. Raises for whatever does not fit."""
    values = {field.name: data[field.name] for field in fields(kind) if field.name in data}
    thing = kind(**values)
    for field in fields(kind):
        if type(getattr(thing, field.name)) is not field.type:
            raise ValueError(field.name)
    return thing


def split_host(text):
    """(host, port) of an address as people type it. Raises ValueError."""
    text = text.strip()
    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = (parts.hostname or "").lower()
    if not re.fullmatch(r"[a-z0-9_.-]{1,253}|[0-9a-f:.]{2,45}", host):
        raise ValueError("not an address")
    return host, parts.port or 443


def split_link(link):
    """(scheme, host, port, rest) of a link to a video. Raises ValueError."""
    parts = urlsplit(link.strip())
    if parts.scheme not in ("rtsp", "rtsps") or not parts.hostname or len(link) > 500 or re.search(r"[\s\x00-\x1f]", link.strip()):
        raise ValueError("not a link to a video")
    query = "&".join(word for word in parts.query.split("&") if word and word.lower() != "enablesrtp")
    return parts.scheme, parts.hostname, parts.port or (7441 if parts.scheme == "rtsps" else 554), (parts.path or "/") + (f"?{query}" if query else "")


class Settings:
    def __init__(self, path=None):
        self.path, self.lock = path or FILE, threading.RLock()
        self.console, self.cameras = None, []
        self.look = {name: first for name, (_, first) in LOOK.items()}
        self.fit = 0            # cameras that this computer manages at the same time, once it has turned out. 0: not known
        self.fine = True        # whether it manages better pictures in large tiles
        self._tidy()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as error:
            log.warning("cannot read the settings: %s", type(error).__name__)
            return
        self._take(data if isinstance(data, dict) else {})

    def _tidy(self):
        """Delete copies that a power cut has left while an earlier version was writing. Each had another name, and the key of the console is in all of them."""
        try:
            for copy in self.path.parent.glob(f"{self.path.name}.*"):
                if COPY.fullmatch(copy.name.removeprefix(f"{self.path.name}.")):
                    copy.unlink()
        except OSError as error:
            log.warning("cannot delete an old copy of the settings: %s", type(error).__name__)

    def _take(self, data):
        try:
            console = _read(Place, data["console"])
            if PIN.fullmatch(console.pin):
                self.console = console
        except (KeyError, TypeError, ValueError):
            pass
        for camera in data["cameras"][:MOST] if isinstance(data.get("cameras"), list) else ():
            try:
                self.cameras.append(_read(Camera, camera))
            except (TypeError, ValueError, KeyError):
                log.warning("a camera in the settings is damaged")
        look = data.get("look")
        for name, (options, _) in LOOK.items():
            value = look.get(name) if isinstance(look, dict) else None
            if any(value is option or type(value) is type(option) and value == option for option in options):
                self.look[name] = value
        if type(data.get("fit")) is int and 0 < data["fit"] <= 16:
            self.fit = data["fit"]
        self.fine = data.get("fine") is not False

    def save(self):
        with self.lock:
            data = {
                "console": asdict(self.console) if self.console else None, "cameras": [asdict(camera) for camera in self.cameras],
                "look": self.look, "fit": self.fit, "fine": self.fine,
            }
            fresh = self.path.with_name(f"{self.path.name}.new")       # always the same name, so that a power cut leaves one copy at most, and only until the next time
            try:
                fresh.unlink(missing_ok=True)
                # Nobody else may read it, not even for the moment until it is complete.
                with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
                    json.dump(data, file)
                    file.flush()
                    os.fsync(file.fileno())
                fresh.replace(self.path)
            except OSError as error:
                log.error("cannot save the settings: %s", type(error).__name__)
                fresh.unlink(missing_ok=True)

    # -- changes ---------------------------------------------------------------------------
    @property
    def ready(self):
        return any(camera.on for camera in self.cameras)

    @property
    def shown(self):
        with self.lock:
            return [camera for camera in self.cameras if camera.on]

    def set_look(self, values):
        """Take what is possible, and ignore the rest."""
        with self.lock:
            before = self.look["layout"]
            for name, value in values.items():
                if name in LOOK and any(type(value) is type(option) and value == option for option in LOOK[name][0]):
                    self.look[name] = value
            if self.look["layout"] != before:
                self.fit, self.fine = 0, True   # other sizes are other work
            self.save()

    def meet_cameras(self, found):
        """The console has these cameras now. New ones wait until somebody wants them, or are all on at first."""
        with self.lock:
            first = not any(not camera.link for camera in self.cameras)
            known = {camera.id: camera for camera in self.cameras}
            there = {camera.id for camera in found}
            before = [asdict(camera) for camera in self.cameras]
            for camera in found:
                if camera.id in known:
                    known[camera.id].name = camera.name
                elif len(self.cameras) < MOST:
                    self.cameras.append(Camera(camera.id, camera.name, first))
            # One that is gone from the console leaves the list. One that is only switched off stays.
            self.cameras = [camera for camera in self.cameras if camera.link or camera.id in there]
            if [asdict(camera) for camera in self.cameras] != before:
                self.save()

    def choose(self, wanted):
        """``wanted``: [(id, on)] in the new order."""
        with self.lock:
            known = {camera.id: camera for camera in self.cameras}
            order = []
            for number, on in wanted:
                camera = known.pop(number, None)
                if camera:
                    camera.on = bool(on)
                    order.append(camera)
            self.cameras, self.fit = order + list(known.values()), 0
            self.fine = True
            self.save()

    def join(self, console):
        with self.lock:
            self.console, self.fit = console, 0
            self.save()

    def add_link(self, name, link, pin):
        with self.lock:
            if len(self.cameras) >= MOST:
                raise ValueError("too many cameras")
            self.cameras.append(Camera(f"link-{secrets.token_hex(6)}", name, True, link, pin))
            self.fit = 0
            self.save()

    def remove_link(self, number):
        with self.lock:
            self.cameras = [camera for camera in self.cameras if camera.id != number or not camera.link]
            self.save()

    def forget(self):
        """The console, its key and its cameras."""
        with self.lock:
            self.console, self.fit, self.cameras = None, 0, [camera for camera in self.cameras if camera.link]
            self.save()
