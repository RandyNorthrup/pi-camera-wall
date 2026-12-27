"""Where the setup page is at this moment, how a phone gets there, and what time it is."""

from contextlib import suppress
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import socket
import struct
import sys
import threading
import time

import numpy as np

log = logging.getLogger(__name__)

PORT = 8080
HOTSPOT = Path("/etc/motion_studio/wifi.json")          # made by the setup scripts of Motion Studio and Motion Games. It stays also while the hotspot is off
SYNCED = Path("/run/systemd/timesync/synchronized")     # there once the system has the time from the network
LINKS = Path("/sys/class/net")
OFF = ("down", "lowerlayerdown", "notpresent")
ADDRESS_OF = 0x8915     # the question to Linux for the address of a link (SIOCGIFADDR)
LOOK = 2.5              # seconds between two looks at the network
_ahead = None           # seconds between the clock of a phone and the one of the system


@dataclass(frozen=True)
class Now:
    """The network at one moment. Addresses are those of the setup page, without http://."""
    lan: tuple = ()         # in the networks of others, the best one first
    wifi: str = ""          # the name of the first one, if it is a Wi-Fi and anybody knows it
    portal: str = ""        # in the hotspot, or "" while that is off
    ssid: str = ""          # of the hotspot
    password: str = ""

    @property
    def ways(self):
        """One address for each network that phones may be in."""
        return [*self.lan[:1], *([self.portal] if self.portal else [])]


# -- what the system says -----------------------------------------------------------------------------
def _own(target):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect((target, 9))  # this only looks up the way and sends nothing
            return probe.getsockname()[0]
        except OSError:
            return ""


def is_here(own):
    """Whether this computer has that address at the moment."""
    if not own:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.bind((own, 0))
            return True
        except (OSError, ValueError):
            return False


def links():
    """{address: whether its link is up}, as far as Linux tells. Other systems say nothing."""
    try:
        import fcntl
    except ImportError:
        return {}
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        for _, name in socket.if_nameindex():
            try:
                answer = fcntl.ioctl(probe, ADDRESS_OF, struct.pack("256s", name.encode()))
                found[socket.inet_ntoa(answer[20:24])] = (LINKS / name / "operstate").read_text(encoding="ascii").strip() not in OFF
            except OSError:
                pass  # a link without an address
    return found


def works(own):
    """The address of a hotspot stays when that ends, and the one of a cable may stay without the cable. Then nobody gets here."""
    return is_here(own) and links().get(own, True)


# -- where the page is ----------------------------------------------------------------------------------
def _read(path):
    """The facts in a file, or none if it is missing or damaged."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _text(data, name):
    return data[name] if isinstance(data.get(name), str) else ""


def _bare(address):
    return address.removeprefix("http://").rstrip("/")


def _host(address):
    return address.split(":")[0]


def _found(console, portal):
    """Our addresses, if nobody has told them. The way to the console is the one that people there have as well."""
    found = []
    for target in (console, "192.0.2.1"):  # the second one belongs to nobody, and stands for the way to the internet
        own = _own(target) if target else ""
        if own and not own.startswith("127.") and own != _host(portal) and f"{own}:{PORT}" not in found and works(own):
            found.append(f"{own}:{PORT}")
    return tuple(found)


def look(console=""):
    """The network at this moment, as a ``Now``. ``console``: the address of the console, not its name."""
    managed = os.environ.get("PI_HOME_NETWORK")     # there if Pi Home has started this program and looks after the network
    data = _read(managed or HOTSPOT)
    ssid, portal = _text(data, "ssid"), _bare(_text(data, "portal_url"))
    on = bool(data.get("ap_enabled") and ssid) and (is_here if managed else works)(_host(portal))
    addresses = data.get("addresses") if managed else None
    told = [_bare(address) for address in addresses if isinstance(address, str)] if isinstance(addresses, list) else []
    lan = tuple(address for address in told if is_here(_host(address)))
    wifi = _text(data, "wifi") if lan and lan[0] == told[0] else ""     # otherwise the name belongs to an address that is gone
    return Now(lan or _found(console, portal), wifi, *((portal, ssid, _text(data, "password")) if on else ()))


def address(now, own):
    """Of the page, for a phone that has come to our address ``own``. That one works in its network, whatever others there are."""
    ways = [now.portal, *now.lan] if now.portal else list(now.lan)
    if own.startswith("127.") and ways:
        return ways[0]
    return next((way for way in ways if _host(way) == own), f"{own}:{PORT}")


# -- codes for phones ------------------------------------------------------------------------------------
def _escape(text):
    for mark in ("\\", ";", ",", ":", '"'):
        text = text.replace(mark, "\\" + mark)
    return text


def join(now):
    """The text that lets a phone join the hotspot."""
    return f"WIFI:T:WPA;S:{_escape(now.ssid)};P:{_escape(now.password)};;" if now.password else f"WIFI:T:nopass;S:{_escape(now.ssid)};;"


def qr(text):
    """The code as rows of True for black, or None without the package qrcode."""
    try:
        import qrcode
    except ImportError:
        return None
    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=1, border=1)
    code.add_data(text)
    code.make(fit=True)
    return np.array(code.get_matrix(), dtype=bool)


class Lookout(threading.Thread):
    """Looks at the network every few seconds, and makes the codes. The videos wait for neither of them. Others read ``now`` and call ``codes``."""

    def __init__(self, console=lambda: ""):
        """``console()`` returns the address or the name of the console, or ""."""
        super().__init__(daemon=True, name="network")
        self.now, self.made = Now(), {}         # made: {text: its code}
        self._console, self._known, self._asking = console, {}, None    # known: {name of the console: its address}
        self._wanted, self._looked = (), -LOOK
        self._wake, self._over = threading.Event(), False

    def codes(self, texts):
        """The codes for these texts, as {text: rows}. One that is not ready yet is missing, and comes within a moment."""
        if texts != self._wanted:
            self._wanted = texts
            self._wake.set()
        return self.made

    def run(self):
        while not self._over:
            try:
                self.step()
            except Exception:
                log.exception("cannot look at the network")
                self.now = Now()    # no code is better than a wrong one
            self._wake.wait(max(0.05, self._looked + LOOK - time.monotonic()))
            self._wake.clear()

    def step(self):
        if time.monotonic() - self._looked >= LOOK:
            self._looked = time.monotonic()
            self._look()
        wanted, made = self._wanted, self.made
        if wanted != tuple(made):
            self.made = {text: made[text] if text in made else qr(text) for text in wanted}

    def _look(self):
        now = look(self._where(self._console()))
        if now != self.now:
            self.now = now

    def _where(self, name):
        """The address of the console. Without a network, a name takes long to look up, and nobody should wait for that."""
        if name and name not in self._known and not (self._asking and self._asking.is_alive()):
            self._asking = threading.Thread(target=self._ask, args=(name,), daemon=True, name="name")
            self._asking.start()
            self._asking.join(0.2)      # an address is its own answer, at once
        return self._known.get(name, "")

    def _ask(self, name):
        with suppress(OSError, ValueError):
            self._known = {name: socket.gethostbyname(name)}

    def close(self):
        self._over = True
        self._wake.set()


# -- the clock -------------------------------------------------------------------------------------------
def set_clock(milliseconds):
    """A phone knows what time it is, and in which time zone. ``milliseconds`` since 1970, as if its local time were UTC."""
    global _ahead
    _ahead = milliseconds / 1000 - time.monotonic()


def clock(ago=0.0):
    """The time some seconds ago as "14:05", or "": a Raspberry Pi has no clock of its own, and a wrong time is worse than none."""
    if _ahead is not None:
        then = time.gmtime(_ahead + time.monotonic() - ago)
    elif sys.platform != "linux" or SYNCED.exists():
        then = time.localtime(time.time() - ago)
    else:
        return ""
    return f"{then.tm_hour}:{then.tm_min:02d}"
