"""Leads one video stream from the console to the decoder, through a connection whose certificate has been checked.

FFmpeg speaks RTSPS as well, but it does not look at certificates unless a real
authority has signed them. So the encryption ends here, in the same process, and
FFmpeg reads plain RTSP from an address that only this computer can reach.
"""

import logging
import select
import socket
import ssl
import threading
import time

from . import trust

log = logging.getLogger(__name__)

SILENCE = 12.0          # seconds without any data until the console counts as gone
CHUNK = 65536
MOST = 1 << 20          # bytes that are passed on at once
# A console sends each small part of a picture by itself, hundreds in a second. Waking up for every one of them
# would cost a Raspberry Pi more than decoding, so they are collected for a moment.
GATHER = 0.02
CALM = 0.5              # seconds after a request of the decoder in which every answer is passed on at once


class Tunnel(threading.Thread):
    """Good for one connection. ``address`` is what the decoder opens instead of the link."""

    def __init__(self, host, port, path, pin):
        super().__init__(daemon=True, name="tunnel")
        self.host, self.port, self.pin = host, port, pin
        self.error = None               # why there is no connection to the console
        self._over = False
        self._door = socket.create_server(("127.0.0.1", 0), backlog=1)
        self._door.settimeout(trust.TIMEOUT)
        here = f"127.0.0.1:{self._door.getsockname()[1]}"
        self.address = f"rtsp://{here}{path}"
        shown = f"[{host}]" if ":" in host else host
        self._names = f"rtsp://{here}/".encode(), f"rtsps://{shown}:{port}/".encode()
        self.start()

    def run(self):
        try:
            with self._door:
                decoder, _ = self._door.accept()
        except OSError:
            return
        with decoder:
            try:
                console = trust.connect(self.host, self.port, self.pin)
            except OSError as error:
                self.error = error
                return
            with console:
                try:
                    self._lead(decoder, console)
                except OSError as error:
                    log.debug("a stream has ended: %s", type(error).__name__)

    def _lead(self, decoder, console):
        decoder.settimeout(SILENCE)
        console.setblocking(False)
        heard = asked = time.monotonic()
        while not self._over:
            ready = [console] if console.pending() else select.select([decoder, console], [], [], 1.0)[0]
            now = time.monotonic()
            if decoder in ready:
                data = decoder.recv(CHUNK)
                if not data:
                    return
                asked = now
                # The console expects its own address in the requests.
                console.settimeout(SILENCE)
                console.sendall(data.replace(*self._names))
                console.setblocking(False)
            if console in ready:
                heard = now
                if now - asked > CALM:
                    time.sleep(GATHER)
                data, more = self._read(console)
                if data:
                    decoder.sendall(data)
                if not more:
                    return
            elif now - heard > SILENCE:
                return

    @staticmethod
    def _read(console):
        """(everything that has come, whether the connection is still there)"""
        parts, size = [], 0
        while size < MOST:
            try:
                part = console.recv(CHUNK)
            except (ssl.SSLWantReadError, ssl.SSLWantWriteError):
                break
            if not part:
                return b"".join(parts), False
            parts.append(part)
            size += len(part)
        return b"".join(parts), True

    def close(self):
        self._over = True
        self._door.close()
