"""The official local interface of UniFi Protect, as far as a wall of cameras needs it.

https://developer.ui.com/protect describes it. It lives on the console itself,
works without the internet, and wants a key that an administrator makes there.
"""

from dataclasses import dataclass
import http.client
import json
import logging
import re
import time
from urllib.parse import urlsplit

from . import trust

log = logging.getLogger(__name__)

BASE = "/proxy/protect/integration/v1"
QUALITIES = "low", "medium", "high"
LARGEST = 8 << 20
IDENTITY = re.compile(r"[A-Za-z0-9_-]{1,64}")
KEY = re.compile(r"[\x21-\x7e]{8,512}")
PATIENT = 3             # times to wait when the console wants a pause


class Trouble(Exception):
    """``kind``: "away", "changed", "key", "old" (no such interface) or "answer"."""

    def __init__(self, kind, found=""):
        super().__init__(kind)
        self.kind, self.found = kind, found


@dataclass(frozen=True)
class Found:
    id: str
    name: str
    online: bool


class _Connection(http.client.HTTPConnection):
    """HTTPS that compares the certificate before anything is sent."""

    def __init__(self, host, port, pin, timeout):
        super().__init__(host, port, timeout=timeout)
        self.pin = pin

    def connect(self):
        self.sock = trust.connect(self.host, self.port, self.pin, self.timeout)


class Console:
    def __init__(self, host, port, pin, key):
        self.host, self.port, self.pin, self.key = host, port, pin, key

    def ask(self, method, path, data=None):
        for _ in range(PATIENT):
            code, content, wait = self._ask(method, path, data)
            if code != 429:
                break
            time.sleep(wait)
        if code in (401, 403):
            raise Trouble("key")
        if code == 404:
            raise Trouble("old")
        if not 200 <= code < 300:
            raise Trouble("answer")
        try:
            return json.loads(content)
        except ValueError:
            raise Trouble("old") from None  # an older console shows its web page for everything that it does not know

    def _ask(self, method, path, data):
        connection = _Connection(self.host, self.port, self.pin, trust.TIMEOUT)
        headers = {"X-API-KEY": self.key, "Accept": "application/json"}
        body = None
        if data is not None:
            body, headers["Content-Type"] = json.dumps(data), "application/json"
        try:
            connection.request(method, BASE + path, body, headers)
            answer = connection.getresponse()
            content = answer.read(LARGEST + 1)
            if len(content) > LARGEST:
                raise Trouble("answer")
            wait = answer.getheader("Retry-After", "")
            return answer.status, content, min(10, int(wait)) if wait.isdecimal() else 1
        except trust.Changed as error:
            raise Trouble("changed", error.found) from error
        except (OSError, http.client.HTTPException) as error:
            raise Trouble("away") from error
        finally:
            connection.close()

    def version(self):
        """Also the quickest way to find out whether the key is good."""
        answer = self.ask("GET", "/meta/info")
        if not isinstance(answer, dict):
            raise Trouble("old")
        return str(answer.get("applicationVersion", ""))

    def name(self):
        """What the owner calls the console."""
        try:
            answer = self.ask("GET", "/nvrs")
        except Trouble:
            return ""
        answer = answer[0] if isinstance(answer, list) and answer else answer
        return str(answer.get("name") or "")[:60] if isinstance(answer, dict) else ""

    def cameras(self):
        answer = self.ask("GET", "/cameras")
        if not isinstance(answer, list):
            raise Trouble("answer")
        found = []
        for camera in answer:
            if isinstance(camera, dict) and IDENTITY.fullmatch(str(camera.get("id", ""))):
                name = str(camera.get("name") or camera.get("type") or "Camera")
                found.append(Found(camera["id"], name[:60], camera.get("state") == "CONNECTED"))
        return found

    def links(self, camera):
        """The ways to its video, as {quality: (port, path)}. What does not exist yet is switched on."""
        path = f"/cameras/{camera}/rtsps-stream"
        links = _links(self.ask("GET", path))
        missing = [quality for quality in QUALITIES if quality not in links]
        if missing:
            try:
                links |= _links(self.ask("POST", path, {"qualities": missing}))
            except Trouble as trouble:
                if not links:
                    raise
                log.info("not every quality can be switched on: %s", trouble)
        return links

    def events(self, over, told):
        """Tell ``told(camera, kind)`` about doorbells ("ring") and people ("person"), until the connection ends."""
        import websocket

        try:
            line = trust.connect(self.host, self.port, self.pin)
        except trust.Changed as error:
            raise Trouble("changed", error.found) from error
        except OSError as error:
            raise Trouble("away") from error
        news, known = None, []
        try:
            news = websocket.create_connection(
                f"wss://{self.host}:{self.port}{BASE}/subscribe/events", socket=line, header=[f"X-API-KEY: {self.key}"], timeout=trust.TIMEOUT)
            news.settimeout(5.0)
            quiet = 0
            while not over.is_set():
                try:
                    text = news.recv()
                    quiet = 0
                except websocket.WebSocketTimeoutException:
                    quiet += 1
                    if quiet % 4 == 0:
                        news.ping()
                    if quiet > 24:
                        raise Trouble("away") from None
                    continue
                if not text:
                    raise Trouble("away")
                event = _event(text)
                if event and event not in known:
                    known = [*known[-50:], event]
                    told(event[1], event[2])
        except websocket.WebSocketBadStatusException as error:
            raise Trouble("key" if error.status_code in (401, 403) else "old") from error
        except (OSError, websocket.WebSocketException) as error:
            raise Trouble("away") from error
        finally:
            line.close()


def _links(answer):
    """Only the port and the path count. The console may know itself by another address than we do."""
    links = {}
    if isinstance(answer, dict):
        for quality in QUALITIES:
            try:
                parts = urlsplit(answer.get(quality) or "")
                port = parts.port or 322
            except (ValueError, AttributeError, TypeError):
                continue
            if parts.scheme == "rtsps" and re.fullmatch(r"/[A-Za-z0-9._~/-]{1,200}", parts.path):
                links[quality] = port, parts.path  # without ?enableSrtp: the connection itself is encrypted already
    return links


def _event(text):
    """(number of the event, camera, "ring" or "person"), or None."""
    try:
        item = json.loads(text)["item"]
        kind, camera, number = item["type"], item["device"], item["id"]
        if kind == "ring":
            return str(number), str(camera), "ring"
        if kind.startswith("smartDetect") and "person" in (item.get("smartDetectTypes") or ()) and not item.get("end"):
            return str(number), str(camera), "person"
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return None
