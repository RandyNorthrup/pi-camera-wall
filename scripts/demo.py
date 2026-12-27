"""Shows the wall with cameras that exist only on this computer. Nothing leaves it, and no settings are touched.

    python scripts/demo.py                  nine cameras, ready
    python scripts/demo.py --cameras 6
    python scripts/demo.py --fresh          from the first step on. The key is printed
    python scripts/demo.py --pictures DIR   saves pictures of every screen, without a window
    python scripts/demo.py --serve ADDRESS  only the console, at this address of this computer, for a wall on another one
"""

import argparse
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import fake

from camera_wall import app, network, settings, trust
from camera_wall.settings import Place, Settings

NAMES = (
    "Front door", "Reception", "Parking lot", "Loading dock", "Warehouse", "Back gate", "Hallway", "Server room", "Roof",
    "Workshop", "Office", "Stairs", "Garage", "Yard", "Kitchen", "Street",
)


def prepare(folder, count, fresh=False):
    """A console with cameras, and settings in a folder of their own."""
    console = fake.Console(folder, [fake.Camera(number + 1, name) for number, name in enumerate(NAMES[:count])])
    settings.FILE = folder / "settings.json"
    os.environ["CAMERA_WALL_FIND"] = f"127.0.0.1:{console.find()}"
    os.environ["CAMERA_WALL_FIND_HTTPS"] = str(console.port)
    if not fresh:
        kept = Settings()
        kept.join(Place("127.0.0.1", console.port, console.pin, fake.KEY, "Front Office", console.pin))
    return console


def pictures(folder, out, count):
    """Every screen, drawn without a window."""
    from PIL import Image

    from camera_wall.draw import Pen
    from camera_wall.keeper import Keeper
    from camera_wall.seal import Door
    from camera_wall.wall import Wall

    out.mkdir(parents=True, exist_ok=True)
    network.look = lambda console="": network.Now(("192.168.1.50:8080",))
    console = prepare(folder, count, True)
    kept, door = Settings(), Door()
    door.code = "K7M2QX"
    keeper = Keeper(kept)
    wall = Wall(kept, keeper, door, home=True, pen=Pen((1920, 1080), hidden=True))

    def go(seconds, *words):
        wall.pads.words += words
        if words:
            wall.pads.idle = 0.0
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if wall.frame(1 / 30):
                wall.pen.finish()
            time.sleep(1 / 60)

    def save(name):
        wall._drawn = None
        wall.frame(0)
        Image.fromarray(wall.pen.screenshot()).save(out / f"{name}.png")
        wall.pen.finish()

    go(0.5)
    save("1-setup")
    kept.join(Place("127.0.0.1", console.port, console.pin, fake.KEY, "Front Office", console.pin))
    keeper.refresh()
    go(2.5)
    save("2-connecting")
    go(10)
    save("3-wall")
    go(0.2, "right")
    save("4-focus")
    go(5, "ok")
    save("5-large")
    go(1, "back", "menu")
    save("6-menu")
    go(0.5, "ok")
    save("7-code")
    go(1, "back")
    door.show()
    go(0.3)
    save("8-card")
    door.hide()
    console.cameras[1].frozen = console.cameras[4].online = False
    console.cameras[2].frozen = True
    go(8)
    save("9-trouble")
    kept.set_look({"layout": "large"})
    go(4)
    save("10-large-first")
    wall.pads.idle = 1000
    kept.set_look({"attention": "ring"})
    keeper.called = console.cameras[0].id, "ring", time.monotonic()
    go(5)
    save("11-doorbell")
    keeper.trouble = "changed"
    keeper.called = None
    wall.small()
    go(1)
    save("12-changed")
    keeper.close()
    wall.close()


def serve(folder, count, address, seconds):
    """A console for a real wall somewhere else in the network. The doorbell rings once a minute."""
    console = fake.Console(folder, [fake.Camera(number + 1, name) for number, name in enumerate(NAMES[:count])], where=address, port=7443, video_port=7441)
    print(f"At the setup page of the wall, type the address {console.host} and the key {fake.KEY}", flush=True)
    until = time.monotonic() + (seconds or 1e9)
    while time.monotonic() < until:
        time.sleep(min(60, max(0.0, until - time.monotonic())))
        console.tell("ring", console.cameras[0])


def _told(init):
    """Print the code that nobody can see without a window."""
    def told(door):
        init(door)
        print(f"code {door.code}", flush=True)
    return told


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cameras", type=int, default=9, choices=range(1, len(NAMES) + 1), metavar="1-16")
    parser.add_argument("--fresh", action="store_true", help="begin with the setup")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--pictures", type=Path, metavar="DIR")
    parser.add_argument("--serve", metavar="ADDRESS", help="only the console, for a wall on another computer")
    parser.add_argument("--hidden", action="store_true", help="no window, only the setup page")
    parser.add_argument("--seconds", type=float, default=0, help="end by itself")
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        if options.serve:
            serve(Path(name), options.cameras, options.serve, options.seconds)
        elif options.pictures:
            pictures(Path(name), options.pictures, options.cameras)
        else:
            console = prepare(Path(name), options.cameras, options.fresh)
            if options.hidden:
                app.Door.__init__ = _told(app.Door.__init__)
            print(f"console {console.host}, key {fake.KEY}, certificate {trust.readable(console.pin)[:23]}…", flush=True)
            over = threading.Event()
            if options.seconds:
                threading.Timer(options.seconds, over.set).start()
            app.run(over, port=options.port, host="127.0.0.1", hidden=options.hidden)
    os._exit(0)


if __name__ == "__main__":
    main()
