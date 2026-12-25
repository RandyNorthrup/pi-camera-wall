"""Where this computer is in the network, and what time it is."""

import json
from pathlib import Path
import socket
import sys
import time

import numpy as np

PORT = 8080
HOTSPOT = Path("/etc/motion_studio/wifi.json")          # made by the setup scripts of Motion Studio and Motion Games
SYNCED = Path("/run/systemd/timesync/synchronized")     # there once the system has the time from the network
_ahead = None           # seconds between the clock of a phone and the one of the system


def _own(target):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect((target, 9))  # this only looks up the way and sends nothing
            return probe.getsockname()[0]
        except OSError:
            return ""


def addresses(console=""):
    """Of the setup page, the best one first. The way to the console is the one that people there have as well."""
    found = []
    try:
        if console:
            console = socket.gethostbyname(console)
    except OSError:
        console = ""
    for target in (console, "192.0.2.1"):  # the second one belongs to nobody, and stands for the way to the internet
        own = _own(target) if target else ""
        if own and not own.startswith("127.") and f"{own}:{PORT}" not in found:
            found.append(f"{own}:{PORT}")
    try:
        wifi = json.loads(HOTSPOT.read_text(encoding="utf-8"))
        if wifi.get("ap_enabled") and str(wifi.get("portal_url", "")).startswith("http://"):
            found.append(wifi["portal_url"].removeprefix("http://"))
    except (OSError, ValueError, AttributeError):
        pass
    return found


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
