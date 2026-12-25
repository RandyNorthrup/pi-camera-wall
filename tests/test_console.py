"""The console: its certificate, its interface, and finding it."""

import json
import logging
import threading

from conftest import wait
import fake
import pytest

from camera_wall import find, protect, trust
from camera_wall.protect import Console, Trouble


@pytest.fixture()
def known(console):
    return Console("127.0.0.1", console.port, console.pin, fake.KEY)


def test_the_first_contact_remembers_the_certificate(console):
    assert trust.meet("127.0.0.1", console.port) == console.pin
    trust.connect("127.0.0.1", console.port, console.pin).close()
    assert trust.readable(console.pin).count(":") == 31


def test_a_stranger_never_gets_the_key(console, known):
    old = console.pin
    console.restart(new_certificate=True)
    console.asked.clear()
    with pytest.raises(Trouble) as trouble:
        known.cameras()
    assert (trouble.value.kind, trouble.value.found) == ("changed", console.pin) and console.pin != old
    assert not console.asked, "nothing has been sent"
    with pytest.raises(ValueError):
        trust.connect("127.0.0.1", console.port, "")


def test_a_signed_certificate_is_checked_the_usual_way(console):
    with pytest.raises(trust.Changed) as changed:
        trust.connect("127.0.0.1", console.port, trust.AUTHORITY)
    assert changed.value.found == console.pin


def test_version_name_and_cameras(console, known):
    console.cameras[1].online = False
    assert (known.version(), known.name()) == ("7.3.70", "Front Office")
    assert [(camera.name, camera.online) for camera in known.cameras()] == [("Front door", True), ("Parking lot", False), ("Warehouse", True)]


def test_videos_are_switched_on_once(console, known):
    camera = console.cameras[0]
    camera.tokens["medium"] = "/there-already"
    links = known.links(camera.id)
    assert links["medium"] == (console.video_port, "/there-already") and set(links) == {"low", "medium", "high"}
    assert [body for method, _, body in console.asked if method == "POST"] == [{"qualities": ["low", "high"]}]
    assert known.links(camera.id) == links and len([1 for method, *_ in console.asked if method == "POST"]) == 1


def test_a_console_that_switches_nothing_on(console, known):
    console.refuse_post = True
    with pytest.raises(Trouble):
        known.links(console.cameras[0].id)
    console.cameras[0].tokens["high"] = "/by-hand"
    assert known.links(console.cameras[0].id) == {"high": (console.video_port, "/by-hand")}


def test_what_can_go_wrong(console, known, monkeypatch):
    def kind(console):
        with pytest.raises(Trouble) as trouble:
            console.version()
        return trouble.value.kind

    assert kind(Console("127.0.0.1", console.port, console.pin, "wrong-key")) == "key"
    monkeypatch.setattr(protect, "BASE", "/somewhere/else")
    assert kind(known) == "old"
    console.stop()
    assert kind(known) == "away"


@pytest.mark.parametrize("answer", [None, [], {"low": 5}, {"low": "http://a/b"}, {"low": "rtsps://a:99999/b"}, {"low": "rtsps://a/b c"}])
def test_links_that_make_no_sense(answer):
    assert protect._links(answer) == {}
    assert protect._links({"low": "rtsps://a:7441/x\r\nPLAY"})["low"] == (7441, "/xPLAY"), "no second line in a request"


def test_events(console, known):
    over, heard = threading.Event(), []
    thread = threading.Thread(target=lambda: known.events(over, lambda *event: heard.append(event)), daemon=True)
    thread.start()
    wait(lambda: console.listeners)
    door, lot, _ = console.cameras
    console.tell("motion", door)
    console.tell("smartDetectZone", lot, smartDetectTypes=["vehicle"])
    console.tell("smartDetectZone", lot, smartDetectTypes=["person", "vehicle"])
    console.tell("smartDetectZone", lot, smartDetectTypes=["person"], end=5)
    console.listeners[0](b"nonsense")
    console.tell("ring", door, padding="x" * 200)
    wait(lambda: len(heard) >= 2)
    assert heard == [(lot.id, "person"), (door.id, "ring")]
    over.set()
    thread.join(8)
    assert not thread.is_alive()
    with pytest.raises(Trouble) as trouble:
        Console("127.0.0.1", console.port, console.pin, "wrong").events(threading.Event(), print)
    assert trouble.value.kind == "key"


def test_finding_consoles(console, monkeypatch):
    monkeypatch.setenv("CAMERA_WALL_FIND", f"127.0.0.1:{console.find()}")
    monkeypatch.setenv("CAMERA_WALL_FIND_HTTPS", str(console.port))
    assert find.consoles(0.3) == [{"name": "Front Office é", "host": console.host}]
    monkeypatch.setenv("CAMERA_WALL_FIND_HTTPS", str(console.video_port))
    assert find.consoles(0.3) == [], "a device without Protect"


@pytest.mark.parametrize("data", [b"", b"\x01", b"\x01\x00\x00\x00", b"\x01\x00\x00\x09\x0b\x00\xffshort", b"\x07\x00\x00\x04\x0b\x00\x01x", b"\x01\x00\xff\xff\x0b"])
def test_answers_of_other_devices(data):
    assert find.label(find.fields(data)) == ""


def test_the_question_goes_to_every_network(monkeypatch):
    monkeypatch.delenv("CAMERA_WALL_FIND")
    nets = [{"addr_info": [{"local": "192.168.1.5", "broadcast": "192.168.1.255"}]}, {"addr_info": [{"local": "127.0.0.1"}]}, {"addr_info": [{"local": "10.0.0.2", "broadcast": "10.0.0.255"}]}]
    monkeypatch.setattr(find.subprocess, "run", lambda *_, **__: type("Answer", (), {"stdout": json.dumps(nets)}))
    assert find._targets() == [("192.168.1.5", [("192.168.1.255", 10001), ("233.89.188.1", 10001)]), ("10.0.0.2", [("10.0.0.255", 10001), ("233.89.188.1", 10001)])]


def test_nothing_about_cameras_in_the_log(console, kept, look_after, caplog):
    caplog.set_level(logging.DEBUG)
    keeper = look_after(kept)
    wait(lambda: len(keeper.views) == 3 and all(view.stream and view.stream.live for view in keeper.views))
    console.restart(new_certificate=True)
    wait(lambda: keeper.trouble == "changed")
    kept.console.key = "wrong-key-123"
    keeper.refresh()
    said = " ".join(record.getMessage() for record in caplog.records)
    secrets = [fake.KEY, "wrong-key", "127.0.0.1", *(camera.name for camera in console.cameras), *(token for camera in console.cameras for token in camera.tokens.values())]
    assert not [secret for secret in secrets if secret in said]
