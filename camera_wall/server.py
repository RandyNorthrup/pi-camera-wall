"""The setup page, for a phone or a computer in the same network.

Without the code from the TV it says nothing about the cameras. With it, every
message is sealed (see seal.py). The page never gets the key of the console, a
link to a video or a picture of a camera.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import re
import threading
import time

from . import find, network, trust
from .keeper import meet_videos
from .protect import KEY, Console, Trouble
from .settings import LOOK, Place, split_host, split_link

log = logging.getLogger(__name__)

WEB, ASSETS = Path(__file__).resolve().parent / "web", Path(__file__).resolve().parent / "assets"
FILES = {
    "/": (WEB / "index.html", "text/html; charset=utf-8"), "/wall.css": (WEB / "wall.css", "text/css; charset=utf-8"),
    "/wall.js": (WEB / "wall.js", "text/javascript; charset=utf-8"), "/nacl.js": (WEB / "nacl.js", "text/javascript; charset=utf-8"),
    "/icon.svg": (WEB / "icon.svg", "image/svg+xml"),
    "/wall-medium.ttf": (ASSETS / "MPLUS1p-Medium.ttf", "font/ttf"), "/wall-bold.ttf": (ASSETS / "MPLUS1p-Bold.ttf", "font/ttf"),
}
HEADERS = (
    ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
    ("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
)
# Addresses that phones and computers open to find out whether a network has a page of its own.
PROBES = {
    "/generate_204", "/gen_204", "/hotspot-detect.html", "/library/test/success.html", "/connecttest.txt", "/ncsi.txt",
    "/canonical.html", "/success.txt", "/redirect", "/fwlink",
}
APPLE = {"/hotspot-detect.html", "/library/test/success.html"}
SUCCESS = b"<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>"
LARGEST = 20000
RETRY = 3.0             # seconds until the port is tried again
CALM = 10.0             # seconds between two wishes to see the code
NAME = re.compile(r"[^\x00-\x1f\x7f]{1,60}")
SENTENCES = {
    "away": "Nobody answers at this address. Is it right, and is the console in the same network?",
    "key": "The console does not accept this key. Copy it again, or make a new one.",
    "old": "This console has no local interface for UniFi Protect. Is UniFi Protect installed there, in version 5.3 or later?",
    "changed": "The console shows a different certificate than before.",
    "answer": "The console has given an answer that makes no sense. Please try again.",
}


class No(Exception):
    """What was wanted is not possible. The text is for the person at the page."""


class Actions:
    """What the page may ask for. Each method gets the data of the page and returns what it shows next."""

    def __init__(self, settings, keeper, leave=None):
        self.settings, self.keeper, self.leave = settings, keeper, leave

    def act(self, session, message):
        name, data = message.get("do"), message.get("with")
        action = getattr(self, f"do_{name}", None) if isinstance(name, str) else None
        if action is None:
            raise No("That is not possible.")
        try:
            return action(session, data if isinstance(data, dict) else {})
        except Trouble as trouble:
            raise No(SENTENCES[trouble.kind]) from trouble

    def do_state(self, _session, _data):
        settings, keeper = self.settings, self.keeper
        views = {view.id: view for view in keeper.views}
        cameras = []
        for camera in list(settings.cameras):
            view = views.get(camera.id)
            stream = view.stream if view else None
            facts = f"{stream.size[0]} × {stream.size[1]}, {'H.264' if stream.codec.startswith('h264') else stream.codec.upper()}" if stream and stream.live else ""
            state = "" if view is None else "live" if stream and stream.live else "offline" if not view.online and not camera.link else (stream.trouble if stream else "") or "waiting"
            cameras.append({"id": camera.id, "name": camera.name, "on": camera.on, "link": bool(camera.link), "state": state, "facts": facts})
        console = settings.console
        return {
            "console": console and {"name": console.name, "host": console.host if console.port == 443 else f"{console.host}:{console.port}",
                                    "pin": trust.readable(console.pin), "version": keeper.version},
            "trouble": keeper.trouble or ("changed" if keeper.video_trouble else ""),
            "sentence": SENTENCES.get(keeper.trouble, "") or (SENTENCES["changed"] if keeper.video_trouble else ""),
            "found": trust.readable(keeper.found or keeper.video_trouble) if keeper.found or keeper.video_trouble else "",
            "cameras": cameras, "look": settings.look, "options": {name: options for name, (options, _) in LOOK.items()},
            "page": settings.fit, "load": round(100 * min(1, keeper.share)), "home": self.leave is not None,
        }

    def do_find(self, _session, _data):
        return find.consoles()

    def do_meet(self, session, data):
        """The first contact with a console: its certificate, before it gets any key."""
        try:
            host, port = split_host(str(data.get("host", "")))
        except ValueError:
            raise No("This is not an address. It looks like 192.168.1.1.") from None
        try:
            pin = trust.meet(host, port)
        except OSError:
            raise No(SENTENCES["away"]) from None
        session.notes["met"] = host, port, pin
        return {"host": host if port == 443 else f"{host}:{port}", "pin": trust.readable(pin)}

    def do_join(self, session, data):
        """The key has come. It is only kept if the console accepts it."""
        key = str(data.get("key", "")).strip()
        if "met" not in session.notes:
            raise No("Choose the console first.")
        if not KEY.fullmatch(key):
            raise No("This does not look like a key. Copy all of it, without spaces.")
        host, port, pin = session.notes["met"]
        console = Console(host, port, pin, key)
        self.keeper.version = console.version()
        cameras = console.cameras()
        place = Place(host, port, pin, key, console.name())
        for camera in cameras:
            if camera.online:
                try:
                    place.video_pin = meet_videos(host, console.links(camera.id))
                    break
                except Trouble as trouble:
                    log.info("a camera has no video: %s", trouble)
        self.settings.join(place)
        self.settings.meet_cameras(cameras)
        self._again()
        return {"cameras": len(cameras)}

    def do_trust(self, _session, _data):
        """The console has a new certificate, and somebody in front of the TV says that this is fine."""
        console = self.settings.console
        if console is None or not (self.keeper.trouble == "changed" or self.keeper.video_trouble):
            raise No("There is nothing to confirm.")
        try:
            pin = trust.meet(console.host, console.port)
        except OSError:
            raise No(SENTENCES["away"]) from None
        if self.keeper.found and pin != self.keeper.found:
            self.keeper.found = pin
            raise No("The certificate has changed once more. Please compare it again.")
        with self.settings.lock:
            console.pin = pin
            ways = next((view.ways for view in self.keeper.views if view.ways), None)
            console.video_pin = meet_videos(console.host, ways) if ways else ""
            self.settings.save()
        self._again()
        return {}

    def _again(self):
        """Start with everything that has been wrong before."""
        keeper = self.keeper
        keeper.trouble = keeper.found = keeper.video_trouble = ""
        for view in list(keeper.views):
            if not view.link:
                view.ways = {}
        keeper.refresh()

    def do_cameras(self, _session, data):
        wanted = data.get("cameras")
        if not isinstance(wanted, list) or not all(isinstance(camera, dict) and isinstance(camera.get("id"), str) for camera in wanted):
            raise No("That is not possible.")
        self.settings.choose([(camera["id"], camera.get("on") is True) for camera in wanted])
        return {}

    def do_look(self, _session, data):
        self.settings.set_look(data)
        return {}

    def do_more(self, _session, _data):
        """What was too much once may have had another reason."""
        with self.settings.lock:
            self.settings.fit, self.settings.fine = 0, True
            self.settings.save()
        return {}

    def do_point(self, _session, data):
        if not self.keeper.point(data.get("id")):
            raise No("This camera is not there any more.")
        return {}

    def do_link(self, _session, data):
        """A camera of an older console, or of another maker, by its link."""
        name, link = str(data.get("name", "")).strip(), str(data.get("link", "")).strip()
        if not NAME.fullmatch(name):
            raise No("Please give the camera a name.")
        try:
            scheme, host, port, _ = split_link(link)
        except ValueError:
            raise No("This is not a link to a video. It begins with rtsps:// or rtsp://.") from None
        pin = ""
        if scheme == "rtsps":
            try:
                pin = trust.meet(host, port)
            except OSError:
                raise No("Nobody answers at the address in this link.") from None
        try:
            self.settings.add_link(name, link, pin)
        except ValueError:
            raise No("There are too many cameras.") from None
        return {"open": scheme == "rtsp"}

    def do_unlink(self, _session, data):
        self.settings.remove_link(data.get("id"))
        return {}

    def do_forget(self, _session, _data):
        self.settings.forget()
        self.keeper.version = ""
        self._again()
        return {}

    def do_clock(self, _session, data):
        now = data.get("now")
        if type(now) is int and 1.7e12 < now < 9e12 and not network.clock():
            network.set_clock(now)
        return {}

    def do_home(self, _session, _data):
        if self.leave is None:
            raise No("There is no home screen.")
        self.leave()
        return {}


class Handler(BaseHTTPRequestHandler):
    protocol_version, timeout = "HTTP/1.0", 20  # a new connection for each request, so that none leads here once another app is on

    def log_message(self, *_):
        pass

    def send(self, content, kind, code=200, headers=()):
        self.send_response(code)
        for name, value in (("Content-Type", kind), ("Content-Length", str(len(content))), ("Cache-Control", "no-store"), *HEADERS, *headers):
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def json(self, value, code=200):
        self.send(json.dumps(value).encode(), "application/json; charset=utf-8", code)

    def do_GET(self):
        page, path = self.server.page, self.path.split("?")[0]
        if path in PROBES:
            # An iPhone stays in the Wi-Fi once it gets the expected answer.
            if path in APPLE and self.client_address[0] in page.seen:
                self.send(SUCCESS, "text/html")
            else:
                where = network.address(network.look(), self.connection.getsockname()[0])
                self.send(b"", "text/plain", 302, [("Location", f"http://{where}/")])
        elif path in FILES:
            page.seen.add(self.client_address[0])
            file, kind = FILES[path]
            self.send(file.read_bytes(), kind)
        elif path == "/api/hello":
            # "picture": where Pi Home shows this display on a phone. It asks for a proof of its own there.
            self.json({"key": page.door.public, "ready": page.actions.settings.ready, "shown": page.door.visible, "picture": os.environ.get("PI_HOME_WATCH_PAGE", "")})
        else:
            self.json({"error": "There is no such page"}, 404)

    do_HEAD = do_GET

    def do_POST(self):
        length = self.headers.get("Content-Length", "0")
        if not length.isdecimal() or int(length) > LARGEST:
            self.close_connection = True
            self.json({"error": "Too much"}, 413)
            return
        body = self.rfile.read(int(length))
        # Another website cannot send this kind of content without asking first, and nobody answers that.
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            self.json({"error": "Use the page"}, 403)
            return
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            self.json({"error": "That is not possible"}, 400)
        elif self.path == "/api/code":
            self.server.page.show_code()
            self.json({"ok": True})
        elif self.path == "/api/enter":
            try:
                self.json(self.server.page.door.enter(data))
            except ValueError:
                time.sleep(0.5)
                self.json({"error": "code"}, 403)
        elif self.path == "/api/do":
            self._do(data)
        else:
            self.json({"error": "There is no such page"}, 404)

    def _do(self, data):
        page = self.server.page
        try:
            session, message = page.door.open(data)
        except ValueError:
            self.json({"error": "code"}, 403)
            return
        try:
            value = {"value": page.actions.act(session, message)}
        except No as no:
            value = {"error": str(no)}
        except Exception as error:
            log.error("something went wrong at the setup page: %s", type(error).__name__)  # the message could contain an address
            value = {"error": "That did not work. Please try again."}
        self.json(page.door.answer(session, message["count"], value))


class Server(ThreadingHTTPServer):
    daemon_threads, block_on_close = True, False
    request_queue_size = 64         # who may wait at the door. Usually that is 5, less than one browser opens at once

    def handle_error(self, _request, _client):
        log.debug("a request went wrong", exc_info=True)


class Page:
    """Serves until ``close``."""

    def __init__(self, door, actions, port=network.PORT, host=""):
        self.door, self.actions, self.address, self._server = door, actions, (host, port), None
        self.seen, self._asked = set(), -CALM       # seen: addresses that have opened the page
        self._over = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True, name="page")
        self._thread.start()

    def _serve(self):
        while not self._over.is_set():
            try:
                self._server = Server(self.address, Handler)
            except OSError as error:
                log.warning("port %d is taken: %s", self.address[1], error)
                self._over.wait(RETRY)
                continue
            self._server.page = self
            with self._server:
                self._server.serve_forever(0.1)
            return

    @property
    def port(self):
        return self._server.server_port if self._server else 0

    def show_code(self):
        """On the TV. Not too often, so that nobody can disturb the wall with it."""
        now = time.monotonic()
        if now - self._asked >= CALM:
            self._asked = now
            self.door.show()

    def close(self):
        self._over.set()
        if self._server:
            self._server.shutdown()
        self._thread.join(5)
