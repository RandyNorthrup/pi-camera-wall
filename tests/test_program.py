"""The program as a whole: starting, watching, ending."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import urllib.request

from conftest import wait
import helpers
import pygame
import pytest

from camera_wall import app
from camera_wall import watch as watcher
from camera_wall.gl import GLError
from camera_wall.settings import Settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def count(tmp_path, monkeypatch):
    monkeypatch.setenv("COUNT", str(tmp_path / "count"))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(ROOT), str(ROOT / "tests")]))
    return tmp_path / "count"


def test_it_ends_when_the_wall_ends(count):
    assert watcher.watch(helpers.fine, threading.Event()) == 0


def test_it_starts_again_after_a_crash(count):
    assert watcher.watch(helpers.crashes_twice, threading.Event(), first=0.1) == 0 and count.read_text() == "xxx"


def test_it_starts_again_when_nothing_moves(count):
    assert watcher.watch(helpers.freezes_once, threading.Event(), first=0.1, frozen=8.0) == 0 and count.read_text() == "xx"


def test_it_gives_up_if_it_never_works(count):
    assert watcher.watch(helpers.never, threading.Event(), first=0.05) == 1


def test_too_much_memory(count, monkeypatch):
    monkeypatch.setattr(watcher, "memory", lambda pid: 0.9)
    over = threading.Event()
    threading.Timer(4, over.set).start()
    began = time.monotonic()
    assert watcher.watch(helpers.runs, over, first=0.1) in (0, 1) and time.monotonic() - began < 25


def test_the_system_ends_it(count):
    over = threading.Event()
    threading.Timer(2, over.set).start()
    began = time.monotonic()
    assert watcher.watch(helpers.runs, over) == 0 and time.monotonic() - began < 12


@pytest.mark.skipif(sys.platform == "win32", reason="Pi Home needs Linux")
def test_the_home_screen_gives_the_display(count):
    ours, theirs = socket.socketpair()
    result = []
    thread = threading.Thread(target=lambda: result.append(watcher.watch(helpers.takes_display, threading.Event(), line=theirs)))
    thread.start()
    ours.settimeout(20)
    assert ours.recv(1) == b"." and not count.exists(), "it waits until the display is free"
    ours.send(b".")
    thread.join(20)
    assert result == [0] and count.read_text() == "has it" and ours.recv(1) == b""


def test_the_whole_program(console, kept, monkeypatch):
    """Display, setup page and cameras together, until somebody goes home."""
    from camera_wall import wall
    monkeypatch.setenv("PI_HOME", "1")
    over, code, alive, walls = threading.Event(), [], [], []
    known = wall.Wall.frame

    def frame(self, dt, events=()):
        walls[:] = [self]
        return known(self, dt, events)

    monkeypatch.setattr(wall.Wall, "frame", frame)

    def look():
        try:
            wait(lambda: walls and walls[0].views and all(view.stream and view.stream.live for view in walls[0].views), 20)
            walls[0].pads.words += ["back", "up", "up", "ok"]
        except AssertionError:
            code.append("no pictures")
            over.set()

    threading.Thread(target=look, daemon=True).start()
    try:
        assert app.run(over, lambda: alive.append(1), port=0, host="127.0.0.1", hidden=True) == 0
    except (pygame.error, GLError) as error:
        over.set()
        if os.environ.get("CAMERA_WALL_NEEDS_GL"):
            raise
        pytest.skip(f"no OpenGL ES 2: {error}")
    assert not code and len(alive) > 10 and not over.is_set()


@pytest.mark.skipif(not os.environ.get("CAMERA_WALL_NEEDS_GL"), reason="opens a window")
def test_the_real_command(tmp_path):
    """Exactly as the service and Pi Home start it, until the system ends it."""
    with socket.create_server(("127.0.0.1", 0)) as free:
        address = f"127.0.0.1:{free.getsockname()[1]}"
    with open(tmp_path / "log", "w+", encoding="utf-8") as log:
        program = subprocess.Popen([sys.executable, "-u", "-m", "camera_wall"], cwd=ROOT, stdout=log, stderr=log,
                                   env={**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "CAMERA_WALL_LISTEN": address})

        def answers():
            try:
                with urllib.request.urlopen(f"http://{address}/", timeout=2) as page:
                    return b"Camera Wall" in page.read()
            except OSError:
                return False

        try:
            wait(answers, 30)
        finally:
            program.terminate()
            code = program.wait(20)
            log.seek(0)
            text = log.read()
    assert (code == 0 or sys.platform == "win32") and "has ended" not in text and "Traceback" not in text, text


def test_the_watching_process_stays_small():
    """A Raspberry Pi 3 has 1 GB of memory for everything."""
    heavy = "import sys; import camera_wall.watch; print(sorted({'av', 'numpy', 'pygame', 'nacl'} & set(sys.modules)))"
    answer = subprocess.run([sys.executable, "-c", heavy], cwd=ROOT, capture_output=True, text=True, timeout=60, check=True)
    assert answer.stdout.strip() == "[]"


def test_the_description_for_pi_home():
    facts = json.loads((ROOT / "pi-home.json").read_text(encoding="utf-8"))
    assert facts["command"] == ["python3", "-u", "-m", "camera_wall"] and facts["handover"] is True and (ROOT / facts["cover"]).exists()


def test_settings_are_in_the_home_folder(monkeypatch):
    assert Settings().path.name == "settings.json", "tests have their own"
