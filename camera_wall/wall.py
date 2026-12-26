"""What the TV shows: the cameras, one of them large, a menu, and the code for the setup page."""

from dataclasses import dataclass, field
import math
import time

import numpy as np

from . import network
from .draw import H, W, Video
from .layout import Box, fit_in, neighbor, pages, places
from .pads import Pads

GROUND, TILE, TEXT, SOFT = (10, 11, 13), (24, 26, 30), (244, 245, 247), (150, 154, 162)
PANEL, KEY, ACCENT, WARM = (40, 42, 47), (62, 65, 72), (92, 200, 250), (255, 190, 80)
RING = (0, 150, 240), (80, 220, 240)
AWAKE = 6.0             # seconds after the last press until the ring disappears
REST = 300.0            # seconds until a large camera becomes small again by itself
PAUSE = 30.0            # seconds after the last press until the pages turn again
EARLY = 1.0             # seconds before its turn that the next page wakes up
GROW, TURN = 0.25, 0.3
CALLS = {"ring": "Doorbell", "person": "Person"}
WHOLE = Box(W / 2, H / 2, W, H)


@dataclass
class Choice:
    label: str
    act: object                 # what to do. It returns True if the panel stays
    value: object = None        # a function that says how things are now


@dataclass
class Panel:
    title: str
    choices: list
    code: bool = False          # whether it shows the way to the setup page
    focus: int = 0
    key: tuple = field(default_factory=tuple)


def ease(t):
    return t * t * (3 - 2 * t)


def options(settings, name, words):
    """A choice that goes through the values of a setting."""
    values = list(words)

    def act():
        settings.set_look({name: values[(values.index(settings.look[name]) + 1) % len(values)]})
        return True

    return act, lambda: words[settings.look[name]]


def also(ways):
    """The addresses in a sentence."""
    return " or ".join(ways)


class Wall:
    """``leave`` becomes True when somebody wants to go back to the home screen."""

    def __init__(self, settings, keeper, door, *, pen, home=False):
        self.settings, self.keeper, self.door, self.home = settings, keeper, door, home
        self.pen, self.pads = pen, Pads()
        self.pads.idle = AWAKE + PAUSE
        self.leave, self.panel = False, None
        self.slow = False           # set from outside: the display takes too long for a picture
        self.page, self.at, self.since, self.turning = 0, 0, time.monotonic(), None     # turning: (to which page, seconds)
        self.big, self.grown = None, 0.0        # the camera that is large, and how far it has grown
        self.until, self.word = None, ""        # when it gets small again by itself, and why it is large
        self.time, self._drawn, self._codes = 0.0, None, {}     # codes: {text: its picture}
        self._videos, self._answered = {}, None
        self.net = network.Lookout(lambda: settings.console.host if settings.console else "")
        self.net.start()

    def close(self):
        self.net.close()
        self.pads.close()
        self.pen.close()

    # -- what there is ----------------------------------------------------------------------------
    @property
    def views(self):
        return [view for view in self.keeper.views if view is not self.keeper.guest]

    def _pages(self):
        return pages(self.views, self.keeper.most)

    def _here(self):
        """(the cameras of this page, their places)"""
        cut = self._pages()
        self.page = min(self.page, len(cut) - 1)
        views = cut[self.page]
        self.at = min(self.at, max(0, len(views) - 1))
        return views, places(len(views), self.settings.look["layout"], W, H)

    # -- what people do ---------------------------------------------------------------------------
    def open(self, view, *, word="", seconds=None):
        if self.big is None or self.big != view.id:
            self.big, self.grown = view.id, 0.0 if self.big is None else self.grown
        self.word, self.until = word, None if seconds is None else time.monotonic() + seconds

    def small(self):
        self.big = None if self.grown <= 0 else self.big
        self.until, self.word = 0.0, ""

    def _menu(self):
        look, settings = {}, self.settings
        for name, words in (
            ("layout", {"even": "All the same size", "large": "First one large"}), ("names", {True: "On", False: "Off"}),
            ("attention", {"off": "Never", "ring": "The doorbell rings", "person": "A doorbell or a person"}),
        ):
            look[name] = options(settings, name, words)
        choices = [
            Choice("Set up with a phone or computer", self._setup), Choice("Sizes", *look["layout"]), Choice("Names", *look["names"]),
            Choice("Show a camera large when", *look["attention"]),
        ]
        if self.home:
            choices.append(Choice("Back to the home screen", self._leave))
        self.panel = Panel("Camera Wall", [*choices, Choice("Close", lambda: False)])

    def _leave(self):
        self.leave = True

    def _setup(self):
        self.door.show()
        self.panel = Panel("Open this page on a phone or computer", [Choice("Close", self.door.hide)], code=True)
        return True

    def _obey(self, word):
        if self.panel is not None:
            self._in_panel(word)
        elif word == "menu":
            self._menu()
        elif not self.settings.ready:
            if word in ("ok", "back"):  # a remote control has no other keys than arrows, OK and back
                self._menu()
        elif self.big is not None and self.until != 0.0:
            if word in ("back", "ok", "down", "up"):
                self.small()
            else:
                self._next(1 if word == "right" else -1)
        elif word == "back":
            self._menu()
        else:
            self._move(word)

    def _next(self, by):
        views = self.views
        at = next((number for number, view in enumerate(views) if view.id == self.big), 0)
        view = views[(at + by) % len(views)]
        for number, page in enumerate(self._pages()):
            if view in page:
                self.page, self.at = number, page.index(view)
                break
        self.open(view)

    def _move(self, word):
        views, boxes = self._here()
        if not views:
            return
        if word == "ok":
            self.open(views[self.at])
            return
        found = neighbor(boxes, self.at, word)
        if found is not None:
            self.at = found
        elif word in ("left", "right") and len(self._pages()) > 1:
            self.turning = self.turning or [(self.page + (1 if word == "right" else -1)) % len(self._pages()), 0.0]

    def _in_panel(self, word):
        panel = self.panel
        if word in ("back", "menu"):
            self.panel = None
            if panel.code:
                self.door.hide()
        elif word in ("up", "down"):
            panel.focus = (panel.focus + (1 if word == "down" else -1)) % len(panel.choices)
        elif word == "ok" and not panel.choices[panel.focus].act() and self.panel is panel:
            self.panel = None

    def _point(self, click):
        """What the mouse points at gets the focus, and a click chooses it."""
        x, y = self.pads.pointer
        x, y = self._ours(x, y)
        if self.panel is not None:
            for number, box in enumerate(self._rows(self.panel)):
                if box.has(x, y):
                    self.panel.focus = number
                    if click:
                        self._in_panel("ok")
            return
        if not self.settings.ready:
            return
        if self.big is not None:
            if click:
                self.small()
            return
        for number, box in enumerate(self._here()[1]):
            if box.has(x, y):
                self.at = number
                if click:
                    self._obey("ok")

    def _ours(self, x, y):
        """A place on the display in our own coordinates."""
        (width, height), scale = self.pen.size, self.pen.scale
        return (x - (width - W * scale) / 2) / scale, (y - (height - H * scale) / 2) / scale

    # -- time ---------------------------------------------------------------------------------------
    def frame(self, dt, events=()):
        """Returns whether there was something new to draw. If so, the caller finishes it with ``pen.finish()``."""
        for event in events:
            self.pads.handle(event)
        self.pads.update(dt)
        self.time += dt
        words, click = self.pads.take()
        for word in words:
            self._obey(word)
        if self.pads.pointer is not None and (click or self.pads.idle < 0.05 and not words):
            self._point(click)
        self.door.always = not self.settings.ready
        if self.panel is not None and self.panel.code and not self.door.visible:
            self.panel = None  # somebody has given the code. What comes next is on that page
        self._attend()
        self._grow(dt)
        self._turn(dt)
        views, boxes = self._here()
        self.keeper.show(self._seen(views, boxes))
        self.keeper.judge(1 if self._full else len(views), self._large() if self._full else None, self.slow)
        fresh = [self._take(view) for view in self.keeper.views if view.now]
        key = self._key(views)
        if not any(fresh) and key == self._drawn:
            return False
        self._drawn = key
        self._draw(views, boxes)
        return True

    def _key(self, views):
        """Everything that the picture depends on, apart from the videos."""
        moving = self.big is not None and self.grown < 1 or self.turning or self.pads.idle < 0.3
        waiting = any(view.stream is None or not view.stream.live for view in views)
        return (
            self.time if moving else int(self.time * 4) if waiting or not self.settings.ready else 0, self.pads.idle < AWAKE, self.pads.idle < 3, self.big, self.page,
            tuple((view.id, view.name, view.stream is not None and view.stream.live) for view in views), self._code_shown(), self.door.code, self._banner(),
            self.panel and (self.panel.title, self.panel.focus, *(choice.value() for choice in self.panel.choices if choice.value)), self.word, self.net.now, tuple(self.net.made),
            tuple(self.settings.look.values()),
        )

    def _attend(self):
        """A doorbell, a person, or somebody at the setup page wants a camera to be large."""
        now, called = time.monotonic(), self.keeper.called
        if called is not None and called is not self._answered:
            self._answered = called
            camera, kind, when = called
            view = next((view for view in self.views if view.id == camera), None)
            busy = self.pads.idle < PAUSE or self.panel is not None or (self.until and self.word == CALLS["ring"] and kind != "ring")
            if view is not None and now - when < 10 and not busy:
                self.open(view, word=CALLS[kind], seconds=self.settings.look["stay"])
        pointed = self.keeper.pointed
        if pointed is not None:
            view = next((view for view in self.keeper.views if view.id == pointed), None)
            if view is not None:
                self.keeper.pointed = None
                self.open(view, word="This is", seconds=8)
        if self.big is not None and (self.until and now > self.until or self.until is None and self.pads.idle > REST or not self._large()):
            self.small()

    def _large(self):
        return next((view for view in self.keeper.views if view.id == self.big), None)

    def _grow(self, dt):
        if self.big is None:
            return
        away = self.until == 0.0
        self.grown = min(1.0, max(0.0, self.grown + (-dt if away else dt) / GROW))
        if away and self.grown == 0.0:
            guest, self.big, self.until = self.keeper.guest, None, None
            if guest is not None:
                self.keeper.guest = None

    @property
    def _full(self):
        return self.big is not None and self.grown == 1.0

    def _turn(self, dt):
        """The pages turn by themselves, unless somebody is busy."""
        count, now = len(self._pages()), time.monotonic()
        if self.turning is not None:
            page, seconds = self.turning
            self.turning[1] = seconds + dt
            if seconds < TURN / 2 <= seconds + dt:
                self.page, self.at, self.since = page % count, 0, now
            elif seconds + dt >= TURN:
                self.turning = None
        elif count < 2 or self.big is not None or self.panel is not None or self.pads.idle < PAUSE:
            self.since = now
        elif now - self.since > self.settings.look["turn"]:
            self.turning = [(self.page + 1) % count, 0.0]

    def _seen(self, views, boxes):
        """Which cameras are on the display, and how large."""
        if self._full:
            return {self.big: (W * self.pen.scale, True)}
        seen = {view.id: (box.w * self.pen.scale, False) for view, box in zip(views, boxes, strict=True)}
        cut = self._pages()
        if len(cut) > 1 and (self.turning or time.monotonic() - self.since > self.settings.look["turn"] - EARLY):
            page = cut[self.turning[0] % len(cut) if self.turning else (self.page + 1) % len(cut)]
            for view, box in zip(page, places(len(page), self.settings.look["layout"], W, H), strict=True):
                seen.setdefault(view.id, (box.w * self.pen.scale, False))
        if self.big is not None:
            seen[self.big] = W * self.pen.scale, True
        return seen

    def _take(self, view):
        """Get the newest picture of a camera. Returns whether there was one."""
        stream = view.stream
        if stream is None:
            return False
        frame, stream.frame = stream.frame, None
        if frame is None:
            return False
        video = self._videos.get(view.id)
        if video is None:
            alive = {view.id for view in self.keeper.views}
            for number in [number for number in self._videos if number not in alive]:
                self._videos.pop(number).close()
            video = self._videos[view.id] = Video(self.pen)
        video.take(frame)
        return True

    # -- drawing --------------------------------------------------------------------------------------
    def _draw(self, views, boxes):
        pen = self.pen
        pen.begin(GROUND)
        if not self.settings.ready:
            self._draw_setup()
        else:
            if not self._full:
                for number, (view, box) in enumerate(zip(views, boxes, strict=True)):
                    self._draw_tile(view, box, number == self.at)
                self._draw_dots()
            large = self._large()
            if large is not None:
                start = next((box for view, box in zip(views, boxes, strict=True) if view is large), WHOLE)
                self._draw_tile(large, start.towards(WHOLE, ease(self.grown)), False, large=True)
            if self.turning:
                pen.rect(0, 0, W, H, GROUND, 1 - abs(self.turning[1] / (TURN / 2) - 1))
            self._draw_banner()
            if self._code_shown():
                self._draw_card()
        if self.panel is not None:
            self._draw_panel(self.panel)
        if self.pads.pointer is not None and self.pads.idle < 3:
            x, y = self._ours(*self.pads.pointer)
            pen.plate(x, y, 22, 22, 11, TEXT, 0.9)
            pen.plate(x, y, 14, 14, 7, GROUND, 0.95)

    def _draw_tile(self, view, box, focus, *, large=False):
        pen, stream, video = self.pen, view.stream, self._videos.get(view.id)
        live = stream is not None and stream.live
        shown = video is not None and video.names and stream is not None and stream.last is not None
        pen.rect(box.x - box.w / 2, box.y - box.h / 2, box.w, box.h, TILE if not large or self.grown < 1 else GROUND)
        if shown:
            place = fit_in(box, *video.size)
            pen.video(video, place.x, place.y, place.w, place.h, gray=0.0 if live else 0.9, light=1.0 if live else 0.28)
        size = 30 if large else max(17, min(24, box.w / 20))
        if not live and not (shown and stream.waking):
            self._draw_wait(view, stream, box, size)
        elif self.settings.look["names"] or large:
            self._draw_name(view.name, box, size, large)
        if focus and self.pads.idle < AWAKE and self.big is None and self.panel is None:
            pen.ring(box.x, box.y, box.w - 8, box.h - 8, 4, (RING[0], RING[1], RING[0], RING[1]), thick=4.0, glow=2.0)

    def _draw_name(self, name, box, size, large):
        pen = self.pen
        if large and self.word:
            name = f"{self.word}:  {name}"
        wide = min(pen.width(name, size) + size * 1.1, box.w - 16)
        x, y = box.x - box.w / 2 + 8 + (20 if large else 0), box.y + box.h / 2 - 8 - size * 0.8 - (16 if large else 0)
        pen.plate(x + wide / 2, y, wide, size * 1.6, size * 0.4, WARM if large and self.word in CALLS.values() else (0, 0, 0), 0.92 if large and self.word in CALLS.values() else 0.55)
        pen.text(name, x + size * 0.55, y - 1, size, (20, 20, 20) if large and self.word in CALLS.values() else TEXT, align=0.0, fit=wide - size * 1.1)

    def _draw_wait(self, view, stream, box, size):
        """There is no picture right now. Say so, and since when."""
        pen = self.pen
        pen.text(view.name, box.x, box.y - size * 0.9, size * 1.1, TEXT, bold=True, fit=box.w - 24)
        if stream is not None and stream.last is not None:
            ago = time.monotonic() - stream.last
            clock = network.clock(ago)
            minutes = int(ago // 60)
            text = f"No picture since {clock}" if clock else "No picture" if not minutes else f"No picture for {minutes} min" if minutes < 120 else f"No picture for {minutes // 60} h"
        elif not view.online and not view.link and not self.keeper.trouble:
            text = "This camera is offline"
        elif stream is not None and stream.trouble == "large":
            text = "This video is too large for this Raspberry Pi"
        elif stream is not None and stream.trouble == "refused":
            text = "The console does not show this video"
        elif stream is not None and stream.trouble or self.keeper.trouble:
            text = "No picture yet"
        else:
            text = "Connecting"
            for number in range(3):
                glow = 0.25 + 0.75 * max(0.0, math.sin(self.time * 4 - number * 0.7))
                pen.plate(box.x + (number - 1) * size * 0.7, box.y + size * 2.1, size * 0.32, size * 0.32, size, ACCENT, glow)
        pen.text(text, box.x, box.y + size * 0.7, size * 0.9, SOFT, fit=box.w - 24)

    def _draw_dots(self):
        count = len(self._pages())
        if count > 1:
            for number in range(count):
                x = W / 2 + (number - (count - 1) / 2) * 18
                self.pen.plate(x, H - 9, 14, 14, 7, (0, 0, 0), 0.5)
                self.pen.plate(x, H - 9, 8, 8, 4, TEXT if number == self.page else SOFT, 1.0 if number == self.page else 0.6)

    def _banner(self):
        keeper = self.keeper
        kind = keeper.trouble if keeper.trouble in ("key", "changed", "old") else "changed" if keeper.video_trouble else ""
        where = also(self.net.now.ways)
        if not kind:
            if keeper.trouble == "away" and not any(view.stream is not None and view.stream.live for view in self.views):
                return "The UniFi console does not answer" if where else "No network. Is the network cable connected?"
            return ""
        text = {
            "key": "The UniFi console does not accept the key any more.", "changed": "The UniFi console shows a different certificate than before.",
            "old": "UniFi Protect on the console has no local interface.",
        }[kind]
        return f"{text} Open {where} to see what to do." if where else f"{text} Connect this Raspberry Pi to a network to see what to do."

    def _draw_banner(self):
        text = self._banner()
        if text:
            wide = min(W - 60, self.pen.width(text, 21) + 48)
            self.pen.plate(W / 2, 36, wide, 44, 14, WARM, 0.96)
            self.pen.text(text, W / 2, 35, 21, (24, 22, 16), fit=wide - 40)

    # -- the way to the setup page -----------------------------------------------------------------------
    def _code_shown(self):
        return self.door.visible and self.settings.ready and not (self.panel and self.panel.code)

    def _prepare(self):
        """Get the pictures of the codes. They are only made again when their text has changed, and never here: that takes a moment."""
        now, pen = self.net.now, self.pen
        texts = tuple(self._page(way) for way in now.ways) + ((network.join(now),) if now.portal else ())
        for text in [text for text in self._codes if text not in texts]:
            pen.flush()
            image = self._codes.pop(text)
            if image is not None:
                pen.forget(image)
        for text, rows in self.net.codes(texts).items():
            if text in texts and text not in self._codes:
                self._codes[text] = None if rows is None else pen.image(np.dstack([np.where(rows, 0, 255)] * 3 + [np.full(rows.shape, 255)]), smooth=False)

    def _page(self, way):
        """The text that opens the setup page and brings the code along."""
        return f"http://{way}/#{self.door.code}"

    def _qr(self, text, x, y, size):
        self.pen.plate(x, y, size, size, 12, (255, 255, 255))
        if self._codes.get(text) is not None:
            self.pen.draw(self._codes[text], x, y, size - 18, size - 18)

    def _letters(self, x, y, size):
        """The code, with a plate for each letter."""
        code, step = self.door.code, size * 1.12
        for number, letter in enumerate(code):
            at = x + (number - (len(code) - 1) / 2) * step
            self.pen.plate(at, y, size, size * 1.3, size * 0.18, KEY)
            self.pen.text(letter, at, y - 1, size * 0.85, TEXT, bold=True)

    def _draw_setup(self):
        pen, now = self.pen, self.net.now
        pen.text("Camera Wall", W / 2, 84, 46, TEXT, bold=True)
        self._prepare()
        if not now.ways:
            pen.text("There is no network yet.", W / 2, 320, 32, TEXT)
            pen.text("Connect this Raspberry Pi with a network cable, or join the Wi-Fi in its settings.", W / 2, 372, 24, SOFT)
            return
        wide = self._wide(now)
        pen.plate(W / 2, 414, wide, 432, 26, PANEL)
        if now.portal:
            pen.text("Set it up with a phone or a computer", W / 2, 142, 26, SOFT)
            self._draw_ways(now, W / 2 - wide / 2, 424)
        else:
            pen.text("Set it up with a phone or a computer in the same " + (f"Wi-Fi:  {now.wifi}" if now.wifi else "network"), W / 2, 142, 26, SOFT, fit=W - 100)
            self._qr(self._page(now.lan[0]), 376, 396, 288)
            pen.text("Scan this with a phone", 376, 584, 23, SOFT)
            pen.rect(639, 250, 2, 328, KEY)
            pen.text("or open in a browser", 916, 258, 23, SOFT)
            pen.text(now.lan[0], 916, 310, 38, ACCENT, bold=True, fit=500)
            pen.text("and type this code", 916, 398, 23, SOFT)
            self._letters(916, 470, 60)
        pen.text("Press OK for the menu", W / 2, 676, 20, SOFT)

    @staticmethod
    def _wide(now):
        """How much room the ways to the setup page need. A phone in the hotspot needs two codes, and one in another network a third one."""
        return 1080 if not now.portal else 1170 if now.lan else 900

    def _draw_ways(self, now, left, y):
        """The codes while the hotspot is on, around y, and the letters next to them."""
        pen = self.pen
        if now.lan:
            pen.text(f"Phone in {now.wifi or 'the same network'}", left + 138, y - 180, 23, TEXT, bold=True, fit=246)
            self._draw_way(self._page(now.lan[0]), left + 138, y, "Open the page", now.lan[0])
            pen.rect(left + 274, y - 180, 2, 356, KEY)
            left += 270
            pen.text("Any other phone", left + 271, y - 180, 23, TEXT, bold=True)
        self._draw_way(network.join(now), left + 142, y, "1  Join the Wi-Fi", now.ssid, f"Password  {now.password}" if now.password else "")
        self._draw_way(self._page(now.portal), left + 400, y, "2  Open the page", now.portal)
        pen.rect(left + 536, y - 180, 2, 356, KEY)
        pen.text("Or open the address", left + 718, y - 80, 21, SOFT)
        pen.text("in a browser and type this code", left + 718, y - 50, 21, SOFT, fit=330)
        self._letters(left + 718, y + 12, 47)

    def _draw_way(self, text, x, y, title, line, detail=""):
        pen = self.pen
        pen.text(title, x, y - 142, 21, SOFT)
        self._qr(text, x, y - 12, 222)
        pen.text(line, x, y + 124, 23, ACCENT, bold=True, fit=246)
        if detail:
            pen.text(detail, x, y + 156, 19, SOFT, fit=246)

    def _draw_card(self):
        """Somebody at the setup page has asked for the code."""
        pen = self.pen
        x, y = W - 210, H - 118
        pen.plate(x, y, 380, 196, 20, PANEL, 0.97)
        pen.text("Code for the setup page", x, y - 62, 23, SOFT)
        self._letters(x, y + 4, 48)
        pen.text(also(self.net.now.ways) or "No network at the moment", x, y + 68, 20, SOFT, fit=340)

    # -- panels ---------------------------------------------------------------------------------------------
    def _size(self, panel):
        now, rows = self.net.now, 118 + 66 * len(panel.choices)
        if not panel.code:
            return 760, rows
        return (self._wide(now), rows + 384) if now.portal else (980, rows + (330 if now.lan else 130))

    def _rows(self, panel):
        width, height = self._size(panel)
        first = H / 2 + height / 2 - 24 - 66 * len(panel.choices) + 33
        return [Box(W / 2, first + number * 66, width - 56, 56) for number in range(len(panel.choices))]

    def _draw_panel(self, panel):
        pen, (width, height) = self.pen, self._size(panel)
        top = H / 2 - height / 2
        pen.rect(0, 0, W, H, (0, 0, 0), 0.55)
        pen.plate(W / 2, H / 2, width, height, 26, PANEL)
        pen.text(panel.title, W / 2, top + 50, 30, TEXT, bold=True, fit=width - 60)
        if panel.code:
            self._draw_code(top, width)
        for number, (box, choice) in enumerate(zip(self._rows(panel), panel.choices, strict=True)):
            if number == panel.focus:
                pen.ring(box.x, box.y, box.w, box.h, 14, (RING[0], RING[1], RING[0], RING[1]), thick=4.0, glow=6.0)
            pen.plate(box.x, box.y, box.w, box.h, 14, KEY)
            if choice.value is None:
                pen.text(choice.label, box.x, box.y - 1, 24, TEXT)
            else:
                pen.text(choice.label, box.x - box.w / 2 + 24, box.y - 1, 24, TEXT, align=0.0)
                pen.text(choice.value(), box.x + box.w / 2 - 24, box.y - 1, 24, ACCENT, align=1.0, fit=box.w / 2)

    def _draw_code(self, top, width):
        """The way to the setup page, in a panel."""
        pen, now = self.pen, self.net.now
        self._prepare()
        if now.portal:
            self._draw_ways(now, W / 2 - width / 2, top + 278)
        elif now.lan:
            self._qr(self._page(now.lan[0]), W / 2 - 280, top + 242, 280)
            pen.text(f"In the same {f'Wi-Fi:  {now.wifi}' if now.wifi else 'network'}", W / 2 + 180, top + 128, 22, SOFT, fit=480)
            pen.text(now.lan[0], W / 2 + 180, top + 176, 34, ACCENT, bold=True, fit=480)
            pen.text("Code", W / 2 + 180, top + 240, 22, SOFT)
            self._letters(W / 2 + 180, top + 306, 58)
        else:
            pen.text("There is no network at the moment.", W / 2, top + 126, 26, TEXT)
            pen.text("Connect this Raspberry Pi with a network cable or a Wi-Fi. The code then appears here.", W / 2, top + 168, 21, SOFT, fit=width - 60)
