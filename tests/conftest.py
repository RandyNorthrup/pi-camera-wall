"""Tests never touch the settings of the person who runs them, and never leave this computer."""

import json
import os
import time

os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ["CAMERA_WALL_FIND"] = "127.0.0.1:9"

import fake
from nacl.public import Box, PrivateKey, PublicKey
import pytest

from camera_wall import keeper, network, settings, stream
from camera_wall.decoder import Chip
from camera_wall.keeper import Keeper
from camera_wall.seal import Door, _bytes, _text
from camera_wall.server import Actions, Page
from camera_wall.settings import Place, Settings


def wait(what, seconds=12.0):
    """Until ``what()`` is true. Fails if that takes too long."""
    until = time.monotonic() + seconds
    while not (found := what()):
        assert time.monotonic() < until, "this has taken too long"
        time.sleep(0.02)
    return found


@pytest.fixture(autouse=True)
def own_world(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    monkeypatch.setattr(network, "HOTSPOT", tmp_path / "wifi.json")
    monkeypatch.setattr(network, "_ahead", None)
    monkeypatch.setattr(Chip, "broken", True)
    monkeypatch.setattr(stream, "FIRST", 0.2)
    monkeypatch.setattr(stream, "STALE", 1.5)
    monkeypatch.setattr(keeper, "FIRST", 0.2)
    monkeypatch.setattr(keeper, "LOOK", 1.0)


@pytest.fixture()
def console(tmp_path):
    """Three cameras."""
    console = fake.Console(tmp_path, [fake.Camera(1, "Front door"), fake.Camera(2, "Parking lot"), fake.Camera(3, "Warehouse")])
    yield console
    console.stop()
    if console.discovery:
        console.discovery.close()


@pytest.fixture()
def kept(console):
    """The settings after the setup."""
    kept = Settings()
    kept.join(Place("127.0.0.1", console.port, console.pin, fake.KEY, "Front Office", console.pin))
    return kept


@pytest.fixture()
def look_after(request):
    """Makes a keeper, with a thread that says that all cameras are seen."""
    import threading
    over, keepers = threading.Event(), []

    def look_after(kept, seen=lambda views: {view.id: (400, False) for view in views}, **options):
        keeper = Keeper(kept, **options)
        keepers.append(keeper)

        def show():
            while not over.is_set():
                keeper.show(seen(keeper.views))
                time.sleep(0.02)

        threading.Thread(target=show, daemon=True).start()
        return keeper

    yield look_after
    over.set()
    time.sleep(0.05)
    for each in keepers:
        each.close()


class Phone:
    """The other side of the setup page, in Python."""

    def __init__(self, page):
        self.page, self.session, self.count, self.box = page, None, 0, None

    def http(self, method, path, data=None, headers=(("Content-Type", "application/json"),)):
        import http.client
        connection = http.client.HTTPConnection("127.0.0.1", self.page.port, timeout=30)
        connection.request(method, path, data if data is None or isinstance(data, bytes) else json.dumps(data), dict(headers))
        answer = connection.getresponse()
        content = answer.read()
        connection.close()
        return answer.status, content, answer.headers

    def enter(self, code):
        own = PrivateKey.generate()
        self.box = Box(own, PublicKey(_bytes(json.loads(self.http("GET", "/api/hello")[1])["key"])))
        status, content, _ = self.http("POST", "/api/enter", {"key": _text(bytes(own.public_key)), "sealed": _text(bytes(self.box.encrypt(json.dumps({"code": code}).encode())))})
        if status == 200:
            self.session, self.count = json.loads(content)["session"], 0
        return status

    def seal(self, what, count, **data):
        return {"session": self.session, "sealed": _text(bytes(self.box.encrypt(json.dumps({"count": count, "do": what, "with": data}).encode())))}

    def ask(self, what, **data):
        """What the page gets as an answer, or the sentence that it shows."""
        self.count += 1
        status, content, _ = self.http("POST", "/api/do", self.seal(what, self.count, **data))
        assert status == 200
        reply = json.loads(self.box.decrypt(_bytes(json.loads(content)["sealed"])))
        assert reply["to"] == self.count
        return reply["value"].get("error") or reply["value"]["value"]


@pytest.fixture()
def phone(look_after):
    """A phone at the setup page of a wall that knows nothing yet. ``phone.keeper`` and ``phone.kept`` are on the other side."""
    kept, door = Settings(), Door()
    door.always, keeper = True, look_after(kept)
    page = Page(door, Actions(kept, keeper), 0, "127.0.0.1")
    wait(lambda: page.port)
    phone = Phone(page)
    phone.kept, phone.keeper, phone.door = kept, keeper, door
    yield phone
    page.close()
