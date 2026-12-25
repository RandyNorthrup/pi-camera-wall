"""Keeps what the setup page sends unreadable for others in the network.

The page has to come over plain HTTP, because a browser accepts no certificate
of a Raspberry Pi. So the page and this program agree on a secret themselves
(X25519), and seal every message with it (XSalsa20-Poly1305), with TweetNaCl in
the browser and libsodium here. A code on the TV proves that whoever opens the
page is in front of it. SECURITY.md says what this does and does not protect from.
"""

import base64
import binascii
from collections import OrderedDict
import hmac
import json
import secrets
import threading
import time

from nacl.exceptions import CryptoError
from nacl.public import Box, PrivateKey, PublicKey

LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # without those that look alike
LENGTH = 6
TRIES = 5               # wrong codes until there is a new one
IDLE = 3600.0           # seconds until a page has to give the code again
SHOWN = 300.0           # seconds that a code is good for after somebody has asked for it
MOST = 20               # pages at the same time


def _bytes(text):
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, TypeError, ValueError):
        raise ValueError("not a message") from None


def _text(data):
    return base64.b64encode(data).decode()


class _Session:
    def __init__(self, box):
        self.box, self.count, self.used, self.notes = box, 0, time.monotonic(), {}


class Door:
    """Who has seen the code on the TV may come in."""

    def __init__(self):
        self._secret = PrivateKey.generate()
        self.public = _text(bytes(self._secret.public_key))
        self._lock = threading.Lock()
        self._sessions = OrderedDict()
        self._until, self._wrong, self.always = 0.0, 0, False     # always: while nothing is set up, the TV shows the code all the time
        self.code = self._new()

    @staticmethod
    def _new():
        return "".join(secrets.choice(LETTERS) for _ in range(LENGTH))

    # -- the code on the TV ------------------------------------------------------------------
    def show(self):
        """Somebody wants to see the code."""
        with self._lock:
            if not self.visible:
                self.code, self._wrong = self._new(), 0
            self._until = time.monotonic() + SHOWN

    def hide(self):
        self._until = 0.0

    @property
    def visible(self):
        return self.always or time.monotonic() < self._until

    # -- pages -------------------------------------------------------------------------------
    def enter(self, data):
        """{"key", "sealed": {"code"}} from a page. Returns its answer, or raises ValueError if the code is wrong."""
        try:
            box = Box(self._secret, PublicKey(_bytes(data["key"])))
            code = json.loads(box.decrypt(_bytes(data["sealed"])))["code"]
        except (KeyError, TypeError, ValueError, CryptoError):
            raise ValueError("not a message") from None
        with self._lock:
            good = self.visible and isinstance(code, str) and hmac.compare_digest(code.strip().upper().encode(), self.code.encode())
            if not good:
                self._wrong += self.visible
                if self._wrong >= TRIES:
                    self.code, self._wrong = self._new(), 0
                raise ValueError("wrong code")
            number = secrets.token_urlsafe(18)
            self._sessions[number] = _Session(box)
            while len(self._sessions) > MOST:
                self._sessions.popitem(last=False)
            if not self.always:
                self._until = 0.0
        return {"session": number, "sealed": _text(bytes(box.encrypt(b'{"ok": true}')))}

    def open(self, data):
        """(session, message) of a page that has come in before. Raises ValueError for everything else."""
        try:
            with self._lock:
                session = self._sessions[data["session"]]
                if time.monotonic() - session.used > IDLE:
                    del self._sessions[data["session"]]
                    raise KeyError
            message = json.loads(session.box.decrypt(_bytes(data["sealed"])))
            count = message["count"]
        except (KeyError, TypeError, ValueError, CryptoError):
            raise ValueError("unknown page") from None
        with self._lock:
            if type(count) is not int or count <= session.count:  # somebody repeats what has been sent before
                raise ValueError("unknown page")
            session.count, session.used = count, time.monotonic()
        return session, message

    @staticmethod
    def answer(session, count, value):
        """``count`` ties the answer to its question."""
        return {"sealed": _text(bytes(session.box.encrypt(json.dumps({"to": count, "value": value}).encode())))}
