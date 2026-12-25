"""The display, drawn into a hidden window, with real videos."""

from contextlib import suppress
import os
import time
from types import SimpleNamespace

import av
from conftest import wait
import fake
import numpy as np
import pygame
import pytest

from camera_wall import layout, network
from camera_wall import wall as walls
from camera_wall.draw import H, Pen, Video, W
from camera_wall.gl import GLError
from camera_wall.keeper import Keeper
from camera_wall.layout import Box
from camera_wall.seal import Door
from camera_wall.settings import Settings
from camera_wall.wall import Wall


@pytest.fixture()
def pen():
    try:
        pen = Pen(hidden=True)
    except (pygame.error, GLError, OSError) as error:
        if os.environ.get("CAMERA_WALL_NEEDS_GL"):
            raise
        pytest.skip(f"no OpenGL ES 2: {error}")
    yield pen
    with suppress(pygame.error):
        pen.close()


@pytest.fixture()
def show(pen, monkeypatch):
    """Makes a wall."""
    monkeypatch.setattr(network, "addresses", lambda console="": ["192.168.1.50:8080"])
    keepers = []

    def show(kept, home=True):
        keepers.append(Keeper(kept))
        return Wall(kept, keepers[-1], Door(), home=home, pen=pen)

    yield show
    for keeper in keepers:
        keeper.close()


def go(wall, seconds, *words):
    """Let it run, and press these keys."""
    for word in words:
        wall.pads.words.append(word)
        wall.pads.idle = 0.0
        if wall.frame(1 / 30):
            wall.pen.finish()
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if wall.frame(1 / 30):
            wall.pen.finish()
        time.sleep(1 / 60)


def look(wall):
    wall._drawn = None
    assert wall.frame(0)
    seen = wall.pen.screenshot().astype(int)
    assert wall.pen.gl.glGetError() == 0
    wall.pen.finish()
    return seen


def ready(wall):
    return lambda: go(wall, 0.05) or wall.views and all(view.stream and view.stream.live for view in wall.views if view.now)


@pytest.mark.parametrize("form, size", [("yuv420p", (640, 360)), ("nv12", (642, 362)), ("yuvj420p", (630, 352)), ("yuv420p", (1280, 720))])
def test_colors(pen, form, size):
    """What goes into a video comes out on the display, whatever the decoder makes of it."""
    colors = [(200, 40, 40), (40, 180, 60), (50, 70, 210), (128, 128, 128)]
    image = np.zeros((size[1], size[0], 3), np.uint8)
    for number, color in enumerate(colors):
        image[:, number * size[0] // 4:] = color
    frame = av.VideoFrame.from_ndarray(image, format="rgb24")
    large = size[1] >= 720
    frame = frame.reformat(format=form, dst_colorspace="ITU709" if large else "ITU601", dst_color_range="JPEG" if form == "yuvj420p" else "MPEG")
    video = Video(pen)
    for _ in range(2):  # the second time it uses the same textures
        video.take(frame)
        pen.begin((0, 0, 0))
        pen.video(video, W / 2, H / 2, W, H)
        seen = pen.screenshot().astype(int)
    for number, color in enumerate(colors):
        assert np.abs(seen[H // 2, round((number + 0.5) * W / 4)] - color).max() <= 6
    assert np.abs(seen[H // 2, W - 1] - 128).max() <= 6, "the padding of the decoder stays outside"
    pen.begin((0, 0, 0))
    pen.video(video, W / 2, H / 2, W, H, gray=1.0, light=0.5)
    gray = pen.screenshot().astype(int)[H // 2, W // 8]
    assert np.ptp(gray) <= 2 and gray.max() < 80
    video.close()
    assert pen.gl.glGetError() == 0


def test_the_way_to_the_setup_page(show):
    wall = show(Settings())
    wall.door.code = "K7M2QX"
    seen = look(wall)
    code = seen[396 - 100:396 + 100, 376 - 100:376 + 100]
    assert (code.min(2) > 250).mean() > 0.3 and (code.max(2) < 5).mean() > 0.3 and wall.door.visible
    go(wall, 0.05, "ok")
    assert wall.panel.title == "Camera Wall"
    go(wall, 0.05, "up", "up", "ok")
    assert wall.leave, "back to the home screen, with nothing but arrows and OK"


def test_no_network(show, monkeypatch):
    monkeypatch.setattr(network, "addresses", lambda console="": [])
    assert look(show(Settings())).std() > 5


def test_the_wall(show, console, kept):
    wall = show(kept)
    wait(ready(wall))
    go(wall, 0.3)
    seen = look(wall)
    views, boxes = wall._here()
    for camera, box in zip(console.cameras, boxes, strict=True):
        wanted = fake.picture(64, 36, 0, camera.hue)[3, 32].astype(int)
        found = seen[round(box.y - box.h / 2 + box.h * 3.5 / 36), round(box.x)]
        assert np.abs(found - wanted).max() < 25, camera.name
    count = views[0].stream.count
    go(wall, 1.0)
    assert views[0].stream.count > count + 5 and not wall.panel


def test_nothing_new_is_not_drawn(show, console, kept):
    wall = show(kept)
    wait(ready(wall))
    for camera in console.cameras:
        camera.frozen = True
    wait(lambda: go(wall, 0.1) or not any(view.stream is not None and view.stream.live for view in wall.views))
    wall.pads.idle = 100
    drawn = 0
    for _ in range(100):
        drawn += wall.frame(0.0005)
        time.sleep(0.001)
    assert drawn <= 3
    seen = look(wall)
    box = wall._here()[1][0]
    assert seen[round(box.y - box.h / 2 + 12), round(box.x)].max() < 90, "an old picture never looks like a new one"


def test_large_and_back_with_a_remote_control(show, kept):
    wall = show(kept)
    wait(ready(wall))
    go(wall, 0.1, "left")
    assert wall.at == 0
    go(wall, 0.1, "right", "ok")
    view = wall.views[1]
    assert wall.big == view.id
    wait(lambda: go(wall, 0.1) or view.stream is not None and view.stream.size == (1920, 1080) and view.stream.live)
    assert not wall.views[0].streams["low"].visible
    go(wall, 0.5, "right")
    assert wall.big == wall.views[2].id and wall._full
    go(wall, 0.5, "back")
    assert wall.big is None and wall.at == 2 and not wall.leave
    go(wall, 0.1, "back")
    assert wall.panel.title == "Camera Wall", "back leads to the menu, and never out of the program"
    go(wall, 0.1, "back")
    assert wall.panel is None and not wall.leave


def test_the_menu(show, kept):
    wall = show(kept, home=False)
    go(wall, 0.1, "menu", "down", "ok", "down", "ok", "down", "ok")
    assert Settings().look | {"layout": "large", "names": False, "attention": "ring"} == Settings().look
    assert [choice.label for choice in wall.panel.choices][-1] == "Close" and "home" not in " ".join(choice.label for choice in wall.panel.choices)
    go(wall, 0.1, "up", "up", "up", "ok")
    assert wall.panel.code and wall.door.visible and look(wall).max() > 250
    wall.door.hide()
    go(wall, 0.1)
    assert wall.panel is None, "somebody has typed the code"
    wall.door.show()
    seen = look(wall)
    assert (seen[500:700, 890:1260].max(2) > 200).mean() > 0.02, "a page asks for the code"


def test_the_doorbell(show, console, kept):
    kept.set_look({"attention": "ring"})
    kept.look["stay"] = 1.0
    wall = show(kept)
    wait(ready(wall))
    wait(lambda: go(wall, 0.1) or console.listeners)
    console.tell("smartDetectZone", console.cameras[1], smartDetectTypes=["person"])
    console.tell("ring", console.cameras[2])
    wait(lambda: go(wall, 0.05) or wall.big == console.cameras[2].id)
    assert wall.word == "Doorbell"
    wait(lambda: go(wall, 0.05) or wall.big is None)
    go(wall, 0.05, "right")
    console.tell("ring", console.cameras[2])
    go(wall, 1.0)
    assert wall.big is None, "somebody is busy with the wall"


def test_which_one_is_it(show, console, kept):
    kept.meet_cameras([SimpleNamespace(id=camera.id, name=camera.name) for camera in console.cameras])
    kept.choose([(console.cameras[0].id, True), (console.cameras[1].id, False), (console.cameras[2].id, True)])
    wall = show(kept)
    wait(ready(wall))
    assert wall.keeper.point(console.cameras[1].id) and not wall.keeper.point("gone")
    go(wall, 0.6)
    assert wall._large().name == "Parking lot" and len(wall.views) == 2
    wait(lambda: go(wall, 0.05) or wall._large().stream and wall._large().stream.live)
    go(wall, 0.5, "back")
    assert wall.big is None and len(wall.keeper.views) == 2


def test_pages(show, kept, monkeypatch):
    monkeypatch.setattr(walls, "PAUSE", 0.0)
    wall = show(kept)
    kept.fit = 2
    wait(ready(wall))
    assert len(wall._pages()) == 2 and [view.name for view in wall._here()[0]] == ["Front door", "Parking lot"]
    monkeypatch.setattr(walls, "EARLY", 5.0)    # a slow computer needs its time as well
    kept.look["turn"] = 5.6
    names = set()

    def turned():
        go(wall, 0.05)
        views = wall._here()[0]
        names.add(tuple(view.name for view in views))
        return wall.page == 1 and wall.turning is None

    wait(turned)
    assert all(view.stream.live for view in wall._here()[0]), "the pictures are there when the page comes"
    monkeypatch.setattr(walls, "PAUSE", 30.0)
    go(wall, 0.5, "right", "right")
    assert wall.page == 0 and names == {("Front door", "Parking lot"), ("Parking lot", "Warehouse")}


def test_a_slow_display_counts_what_is_on_it(show, kept, monkeypatch):
    wall, heard = show(kept), []
    wait(ready(wall))
    kept.fit = 2
    monkeypatch.setattr(wall.keeper, "judge", lambda *facts: heard.append(facts))
    go(wall, 0.1)
    wall.slow = True
    go(wall, 0.1)
    assert heard[0] == (2, None, False) and heard[-1] == (2, None, True), "two cameras of three are on the page"


def test_the_mouse(show, kept):
    wall = show(kept)
    wait(ready(wall))
    box = wall._here()[1][2]
    place = round(box.x), round(box.y)
    for kind, more in ((pygame.MOUSEMOTION, {}), (pygame.MOUSEBUTTONDOWN, {"button": 1})):
        wall.frame(0.01, [SimpleNamespace(type=kind, pos=place, **more)])
    assert wall.big == wall.views[2].id
    go(wall, 0.5)
    wall.frame(0.01, [SimpleNamespace(type=pygame.MOUSEBUTTONDOWN, pos=(5, 5), button=1)])
    wait(lambda: go(wall, 0.05) or wall.big is None)


@pytest.mark.parametrize("trouble, word", [("key", "does not accept the key"), ("changed", "different certificate"), ("away", "does not answer"), ("old", "local interface")])
def test_what_is_wrong_with_the_console(show, kept, trouble, word):
    wall = show(kept)
    wall.keeper.trouble = trouble
    assert word in wall._banner()


# -- places on the display --------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["even", "large"])
@pytest.mark.parametrize("count", range(1, 17))
def test_every_picture_has_its_own_place(kind, count):
    boxes = layout.places(count, kind, 1280, 720)
    assert len(boxes) == count
    for number, box in enumerate(boxes):
        assert box.x - box.w / 2 >= 0 and box.x + box.w / 2 <= 1280 and box.y - box.h / 2 >= 0 and box.y + box.h / 2 <= 720
        assert abs((box.w + layout.GAP) / (box.h + layout.GAP) - 16 / 9) < 0.01 or kind == "even"
        for other in boxes[:number]:
            assert abs(box.x - other.x) >= (box.w + other.w) / 2 or abs(box.y - other.y) >= (box.h + other.h) / 2
    if kind == "large" and count > 2:
        assert boxes[0].w > boxes[1].w * 1.4


def test_every_camera_can_be_reached_with_arrows():
    for kind in "even", "large":
        for count in range(1, 17):
            boxes, reached, new = layout.places(count, kind, 1280, 720), {0}, [0]
            while new:
                at = new.pop()
                for way in "left", "right", "up", "down":
                    found = layout.neighbor(boxes, at, way)
                    if found is not None and found not in reached:
                        reached.add(found)
                        new.append(found)
            assert len(reached) == count, (kind, count)


def test_pages_are_full():
    assert layout.pages(list(range(5)), 9) == [[0, 1, 2, 3, 4]] and layout.pages([], 9) == [[]]
    assert layout.pages(list(range(11)), 4) == [[0, 1, 2, 3], [4, 5, 6, 7], [7, 8, 9, 10]]


def test_other_shapes():
    assert layout.fit_in(Box(100, 100, 160, 90), 1200, 1600) == Box(100, 100, 67.5, 90) and layout.fit_in(Box(1, 1, 2, 2), 0, 0) == Box(1, 1, 2, 2)
