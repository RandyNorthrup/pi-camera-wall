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

from . import trust

log = logging.getLogger(__name__)

SILENCE = 12.0          # seconds without any data until the console counts as gone
CHUNK = 65536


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
        silent = 0.0
        while not self._over:
            ready = [console] if console.pending() else select.select([decoder, console], [], [], 1.0)[0]
            silent = 0.0 if console in ready else silent + 1.0 if not ready else silent
            if silent >= SILENCE:
                return
            if console in ready:
                console.setblocking(False)
                try:
                    data = console.recv(CHUNK)
                    if not data:
                        return
                    decoder.sendall(data)
                except ssl.SSLWantReadError:
                    pass
                finally:
                    console.settimeout(SILENCE)
            if decoder in ready:
                data = decoder.recv(CHUNK)
                if not data:
                    return
                # The console expects its own address in the requests.
                console.sendall(data.replace(*self._names))

    def close(self):
        self._over = True
        self._door.close()
