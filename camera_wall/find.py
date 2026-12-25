"""Finds UniFi consoles in the own network.

Every UniFi device answers a small question to everybody on UDP port 10001. That
protocol is not documented by its maker. The fields used here are the ones that
the open-source project unifi-discovery describes. Whether UniFi Protect runs on
a device is asked over HTTPS, without a key, and by comparing nothing but the
kind of the answer.
"""

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import logging
import os
import socket
import struct
import subprocess
import time

from . import trust
from .protect import _Connection

log = logging.getLogger(__name__)

QUESTION = b"\x01\x00\x00\x00"
PORT, GROUP = 10001, "233.89.188.1"
NAME, HOSTNAME, PLATFORM, MODEL, PRODUCT = 0x06, 0x0b, 0x0c, 0x14, 0x15
MOST = 64               # devices that are asked whether they have Protect
WAIT = 2.5


def fields(data):
    """The fields of an answer, as {number: bytes}. Nothing, if it is not one."""
    found = {}
    if len(data) < 4 or data[0] > 2:
        return found
    at, end = 4, min(len(data), 4 + struct.unpack_from(">H", data, 2)[0])
    while at + 3 <= end:
        kind, size = struct.unpack_from(">BH", data, at)
        at += 3
        if at + size > end:
            break
        found.setdefault(kind, data[at:at + size])
        at += size
    return found


def label(found):
    for number in NAME, HOSTNAME, PRODUCT, MODEL, PLATFORM:
        text = "".join(c for c in found.get(number, b"").decode("utf-8", "replace") if c.isprintable()).strip()
        if text:
            return text[:60]
    return ""


def _nets():
    """(own address, address for everybody) of each network."""
    try:
        answer = subprocess.run(["/usr/sbin/ip", "-j", "-4", "address"], capture_output=True, text=True, check=True, timeout=5)
        return [(info["local"], info["broadcast"]) for link in json.loads(answer.stdout) for info in link["addr_info"] if "broadcast" in info]
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return [("", "255.255.255.255")]


def _targets():
    """Tests and demonstrations stay on their own computer."""
    only = os.environ.get("CAMERA_WALL_FIND")
    if only:
        host, port = only.rsplit(":", 1)
        return [("", [(host, int(port))])]
    return [(own, [(everybody, PORT), (GROUP, PORT)]) for own, everybody in _nets()]


def devices(wait=WAIT):
    """Everything that answers, as {address: name}."""
    found, lines = {}, []
    try:
        for own, addresses in _targets():
            line = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            lines.append(line)
            line.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            line.settimeout(0.1)
            for address in addresses:
                try:
                    if own:
                        line.bind((own, 0))
                        own = ""
                    line.sendto(QUESTION, address)
                except OSError as error:
                    log.debug("cannot ask everybody: %s", error)
        until = time.monotonic() + wait
        while time.monotonic() < until and lines:
            for line in lines:
                try:
                    data, (address, _) = line.recvfrom(4096)
                except OSError:
                    continue
                name = label(fields(data))
                if name or address not in found:
                    found[address] = name
    finally:
        for line in lines:
            line.close()
    return found


def _protect(address, port=443):
    """Whether UniFi Protect answers there. It wants a sign-in, and that is all we need to know."""
    connection = None
    try:
        pin = trust.meet(address, port, 3.0)
        connection = _Connection(address, port, pin, 3.0)
        connection.request("GET", "/proxy/protect/api")
        return connection.getresponse().status in (401, 403)
    except (OSError, http.client.HTTPException):
        return False
    finally:
        if connection:
            connection.close()


def consoles(wait=WAIT):
    """The consoles with UniFi Protect, as [{"name", "host"}]."""
    port = int(os.environ.get("CAMERA_WALL_FIND_HTTPS", "443"))
    found = sorted(devices(wait).items())[:MOST]
    if not found:
        return []
    with ThreadPoolExecutor(16) as pool:
        good = list(pool.map(lambda item: _protect(item[0], port), found))
    return [{"name": name or "UniFi console", "host": address if port == 443 else f"{address}:{port}"} for (address, name), yes in zip(found, good, strict=True) if yes]
