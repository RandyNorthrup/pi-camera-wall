"""Videos: real TLS, real RTSP, real decoder."""

import time

from conftest import wait
import fake
import pytest

from camera_wall import keeper as keeping
from camera_wall import stream as streaming
from camera_wall.keeper import View, limits
from camera_wall.settings import Camera
from camera_wall.stream import Stream
from camera_wall.tunnel import Tunnel


def live(keeper, *numbers):
    return lambda: keeper.views and all(keeper.views[number].stream is not None and keeper.views[number].stream.live for number in (numbers or range(len(keeper.views))))


@pytest.fixture()
def one(console):
    """Makes a stream of a camera."""
    streams = []

    def one(number=0, quality="low", pin=None, **options):
        camera = console.cameras[number]
        camera.tokens.setdefault(quality, f"/token{number}{quality}")

        def source():
            tunnel = Tunnel("127.0.0.1", console.video_port, camera.tokens.get(quality, "/gone"), pin or console.pin)
            return tunnel.address, tunnel

        stream = Stream(source, **{"visible": True, **options})
        streams.append(stream)
        stream.start()
        return stream

    yield one
    for stream in streams:
        stream.close()


@pytest.mark.parametrize("codec, name", [("libx264", "h264"), ("libx265", "hevc")])
def test_both_kinds_of_video(console, one, codec, name):
    console.cameras[0].codec = codec
    stream = one()
    wait(lambda: stream.live)
    count = stream.count
    time.sleep(1.5)
    assert (stream.size, stream.codec, stream.trouble) == ((640, 360), name, "") and 15 <= stream.count - count <= 32
    asked = [(method, address) for method, address, _ in console.asked if method in ("DESCRIBE", "SETUP", "PLAY")]
    assert asked[0] == ("DESCRIBE", f"rtsps://127.0.0.1:{console.video_port}/token0low"), "the console sees its own address"
    assert [address for method, address in asked if method == "SETUP"] == ["rtsps://192.168.1.1:7441/token0low/trackID=1"], "the video, and not the sound"


def test_a_stranger_shows_no_video(console, one):
    told = []
    stream = one(pin="0" * 64, told=told.append)
    wait(lambda: told)
    assert told[0] == stream.trouble == "changed" and not stream.count and not [1 for method, *_ in console.asked if method == "DESCRIBE"]


def test_it_comes_back_by_itself(console, one):
    camera, stream = console.cameras[0], one()
    wait(lambda: stream.live)
    camera.online = False
    wait(lambda: not stream.live and stream.trouble == "refused")
    assert stream.last, "the wall says since when"
    camera.online = True
    wait(lambda: stream.live)
    console.stop()
    wait(lambda: not stream.live)
    console.start(console.port, console.video_port)
    wait(lambda: stream.live, 20)


def test_a_picture_that_does_not_move_is_no_longer_live(console, one):
    stream = one()
    wait(lambda: stream.live)
    console.cameras[0].frozen = True
    wait(lambda: not stream.live, 4)
    console.cameras[0].frozen = False
    wait(lambda: stream.live)


def test_a_console_that_says_nothing(console, one, monkeypatch):
    monkeypatch.setattr(streaming, "OPEN", 0.5)
    monkeypatch.setattr(streaming, "READ", 0.5)
    console.cameras[0].silent = True
    silent, other = one(0), one(1)
    wait(lambda: other.live and silent.trouble == "away")
    console.cameras[0].silent = False
    wait(lambda: silent.live)


def test_nobody_looks(console, one):
    stream = one(visible=False)
    time.sleep(3.0)
    assert not stream.count and stream.is_alive(), "nothing is decoded"
    connections = len([1 for method, *_ in console.asked if method == "PLAY"])
    stream.visible = True
    began = time.monotonic()
    wait(lambda: stream.live)
    assert time.monotonic() - began < 1.0 and connections == len([1 for method, *_ in console.asked if method == "PLAY"]) == 1, "it was connected all the time"


def test_a_slow_decoder_skips_instead_of_falling_behind(console, one, monkeypatch):
    stream = one()
    wait(lambda: stream.live)
    decode = streaming.Decoder.decode
    monkeypatch.setattr(streaming.Decoder, "decode", lambda self, packet: (time.sleep(0.2), decode(self, packet))[1])
    wait(lambda: stream.late >= 2, 20)
    assert stream.live


def test_a_video_that_is_too_large(console, one):
    told = []
    stream = one(quality="high", largest=1280 * 720, told=told.append)
    wait(lambda: told)
    assert told[0] == stream.trouble == "large" and not stream.count


# -- all of them together ---------------------------------------------------------------------------
def test_from_the_key_to_the_pictures(kept, look_after):
    keeper = look_after(kept)
    wait(lambda: live(keeper)() and len(keeper.views) == 3)
    assert [view.name for view in keeper.views] == ["Front door", "Parking lot", "Warehouse"] and not keeper.trouble and keeper.version == "7.3.70"
    assert {quality for view in keeper.views for quality in view.streams} == {"low"}


def test_one_large_and_back(kept, look_after):
    seen = {"large": None}
    keeper = look_after(kept, lambda views: {views[0].id: (1920, True)} if seen["large"] else {view.id: (400, False) for view in views})
    wait(lambda: len(keeper.views) == 3 and live(keeper)())
    first, other = keeper.views[:2]
    seen["large"] = True
    wait(lambda: first.stream.size == (1920, 1080) and first.stream.live)
    wait(lambda: not other.streams["low"].visible)
    assert set(first.streams) == {"low", "high"} and other.streams["low"].is_alive(), "the others stay connected"
    seen["large"] = False
    wait(lambda: set(first.streams) == {"low"} and live(keeper)())


def test_a_small_computer_takes_the_next_smaller_video(kept, look_after):
    keeper = look_after(kept, lambda views: {view.id: (1920, True) for view in views[:1]}, largest=(1300 * 730, 2048))
    wait(lambda: keeper.views and keeper.views[0].stream and keeper.views[0].stream.size == (1280, 720))
    assert keeper.views[0].cap == "medium"


def test_a_new_certificate_stops_everything_until_somebody_agrees(console, kept, look_after):
    keeper = look_after(kept)
    wait(lambda: len(keeper.views) == 3 and live(keeper)())
    console.restart(new_certificate=True)
    wait(lambda: keeper.trouble == "changed")
    assert keeper.found == console.pin
    console.asked.clear()
    time.sleep(1)
    assert not console.asked


def test_links_that_are_no_longer_good_are_asked_for_again(console, kept, look_after):
    keeper = look_after(kept)
    wait(lambda: len(keeper.views) == 3 and live(keeper)())
    console.stop()
    for camera in console.cameras:
        camera.tokens = {}
    console.start(console.port, console.video_port)
    wait(lambda: not live(keeper)())
    wait(live(keeper), 25)


def test_cameras_come_and_go(console, kept, look_after):
    keeper = look_after(kept)
    wait(lambda: len(keeper.views) == 3 and live(keeper)())
    console.cameras.append(fake.Camera(4, "Roof"))
    wait(lambda: len(kept.cameras) == 4)
    assert not kept.cameras[3].on and len(keeper.views) == 3, "a new one waits until somebody wants it"
    kept.choose([(console.cameras[3].id, True), (console.cameras[0].id, True), (console.cameras[1].id, False)])
    wait(lambda: [view.name for view in keeper.views] == ["Roof", "Front door", "Warehouse"] and live(keeper)())
    del console.cameras[0]
    wait(lambda: [view.name for view in keeper.views] == ["Roof", "Warehouse"])


def test_a_hung_thread_is_replaced(console, kept, look_after, monkeypatch):
    keeper = look_after(kept)
    wait(lambda: len(keeper.views) == 3 and live(keeper)())
    old = keeper.views[0].streams["low"]
    monkeypatch.setattr(Stream, "stuck", property(lambda self: self is old and not self._over.is_set()))
    wait(lambda: keeper.views[0].streams.get("low") not in (None, old) and live(keeper)())
    assert keeper.abandoned == 1


def test_a_camera_by_link(console, look_after):
    from camera_wall.settings import Settings
    camera = console.cameras[0]
    camera.tokens["low"] = "/shared"
    kept = Settings()
    kept.add_link("Yard", f"rtsps://127.0.0.1:{console.video_port}/shared?enableSrtp", console.pin)
    keeper = look_after(kept)
    wait(live(keeper))
    assert keeper.views[0].name == "Yard" and Settings().cameras[0].link


# -- how much is too much -----------------------------------------------------------------------------
def test_less_at_once_if_it_is_too_much(kept, monkeypatch):
    keeper = keeping.Keeper(kept)
    keeper.close()
    now = {"wall": 1000.0, "work": 0.0}
    monkeypatch.setattr(keeping.os, "cpu_count", lambda: 4)
    monkeypatch.setattr(keeping.time, "monotonic", lambda: now["wall"])
    monkeypatch.setattr(keeping.time, "process_time", lambda: now["work"])
    keeper._judged, keeper._settle = (1000.0, 0.0), 0.0

    def go(seconds, share, tiles):
        for _ in range(seconds):
            now["wall"] += 1
            now["work"] += 4 * share
            keeper.judge(tiles)

    go(60, 0.7, 9)
    assert keeper.most == 16 and kept.fine, "busy, but fine"
    keeper.views = [View(Camera(str(number), "x")) for number in range(9)]
    keeper.views[0].now = "medium"
    go(12, 0.95, 9)
    assert not kept.fine and keeper.most == 16, "first the better pictures go"
    go(12, 0.95, 9)
    assert keeper.most == 16, "it waits for the effect"
    go(12, 0.95, 9)
    assert keeper.most == 6
    large = keeper.views[0]
    large.ways = {quality: (1, "/x") for quality in ("low", "medium", "high")}
    now["wall"] += 30
    keeper._judged = now["wall"], now["work"]
    for _ in range(12):
        now["wall"] += 1
        now["work"] += 3.9
        keeper.judge(1, large)
    assert large.cap == "medium" and keeper.most == 6
    from camera_wall.settings import Settings
    assert Settings().fit == 6 and not Settings().fine, "after a restart it knows that already"
    kept.choose([])
    assert keeper.most == 16 and kept.fine


@pytest.mark.parametrize("model, pixels, side", [
    ("Raspberry Pi 3 Model B Plus Rev 1.3", 1920 * 1088, 2048), ("Raspberry Pi 4 Model B Rev 1.4", 1920 * 1088, 4096), ("Raspberry Pi 5 Model B Rev 1.0", 3840 * 2160, 4096),
    ("Raspberry Pi Zero 2 W Rev 1.0", 1920 * 1088, 2048), ("", 1 << 30, 1 << 14)])
def test_what_a_computer_can_show(model, pixels, side):
    assert limits(model) == (pixels, side)
