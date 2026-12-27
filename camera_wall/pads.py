"""Game controllers, keyboard, mouse and the remote control of a TV, as plain words: "ok", "back", "menu", "left", "right", "up", "down"."""

import logging

import pygame
from pygame._sdl2 import controller

log = logging.getLogger(__name__)

PADS = {
    pygame.CONTROLLER_BUTTON_A: "ok", pygame.CONTROLLER_BUTTON_B: "back", pygame.CONTROLLER_BUTTON_DPAD_LEFT: "left", pygame.CONTROLLER_BUTTON_DPAD_RIGHT: "right",
    pygame.CONTROLLER_BUTTON_DPAD_UP: "up", pygame.CONTROLLER_BUTTON_DPAD_DOWN: "down", pygame.CONTROLLER_BUTTON_START: "menu",
}
KEYS = {
    pygame.K_RETURN: "ok", pygame.K_KP_ENTER: "ok", pygame.K_SPACE: "ok", pygame.K_ESCAPE: "back", pygame.K_BACKSPACE: "back",
    pygame.K_LEFT: "left", pygame.K_RIGHT: "right", pygame.K_UP: "up", pygame.K_DOWN: "down", pygame.K_TAB: "right",
    pygame.K_m: "menu", pygame.K_MENU: "menu", pygame.K_F1: "menu",
    # A remote control sends its keys over the HDMI cable. SDL calls them select, back and home.
    0x40000077: "ok", 0x4000010E: "back", 0x4000010D: "menu",
}
WAYS = {"left", "right", "up", "down"}
FIRST, AGAIN = 0.38, 0.13               # seconds until a held direction counts again
FULL = 32767


class Pads:
    def __init__(self):
        self.pads, self.words, self._held = {}, [], {}
        self.pointer, self.click, self.idle = None, False, 0.0
        self.arrow = False              # whether the pointer is a mouse. A finger needs none
        controller.init()

    def handle(self, event):
        kind = event.type
        if kind == pygame.CONTROLLERBUTTONDOWN:
            self._press(PADS.get(event.button))
        elif kind == pygame.CONTROLLERBUTTONUP:
            self._held.pop(PADS.get(event.button), None)
        elif kind == pygame.KEYDOWN:
            self._press(KEYS.get(event.key))
        elif kind == pygame.KEYUP:
            self._held.pop(KEYS.get(event.key), None)
        elif kind in (pygame.FINGERDOWN, pygame.FINGERMOTION):          # a touch screen, or the page of Pi Home that shows the display
            wide, high = pygame.display.get_window_size()
            self.pointer, self.idle, self.arrow = (event.x * wide, event.y * high), 0.0, False
            self.click = self.click or kind == pygame.FINGERDOWN
        elif kind in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN) and getattr(event, "touch", False):
            return                      # with a desktop, a finger comes a second time as a mouse
        elif kind == pygame.MOUSEMOTION:
            self.pointer, self.idle, self.arrow = event.pos, 0.0, True
        elif kind == pygame.MOUSEBUTTONDOWN:
            self.pointer, self.idle, self.arrow = event.pos, 0.0, True
            if event.button == 1:
                self.click = True
            elif event.button == 3:
                self.words.append("menu")
        elif kind == pygame.CONTROLLERDEVICEADDED:
            self._plug(event.device_index)
        elif kind == pygame.CONTROLLERDEVICEREMOVED:
            pad = self.pads.pop(event.instance_id, None)
            if pad is not None:
                pad.quit()      # pygame keeps its file open otherwise
            self._held.clear()

    def _press(self, word):
        self.idle = 0.0
        if word:
            self.words.append(word)
            if word in WAYS:
                self._held[word] = -FIRST

    def _plug(self, index):
        try:
            pad = controller.Controller(index)
            if self.pads.setdefault(pad.as_joystick().get_instance_id(), pad) is not pad:
                pad.quit()      # SDL tells about those that were there at the start twice
                return
            log.info("controller: %s", pad.name)
        except pygame.error as error:
            log.warning("cannot use a controller: %s", error)

    def update(self, dt):
        """Repeat what is held, and let the left stick press directions."""
        self.idle += dt
        for axis, less, more in (pygame.CONTROLLER_AXIS_LEFTX, "left", "right"), (pygame.CONTROLLER_AXIS_LEFTY, "up", "down"):
            much = max((pad.get_axis(axis) / FULL for pad in self.pads.values()), key=abs, default=0.0)
            for word, push in (less, -much), (more, much):
                if push > 0.55 and ("stick", word) not in self._held:
                    self._press(word)
                    self._held.pop(word, None)
                    self._held["stick", word] = -FIRST
                elif push < 0.3:
                    self._held.pop(("stick", word), None)
        for held in self._held:
            self._held[held] += dt
            if self._held[held] >= AGAIN:
                self._held[held], self.idle = 0.0, 0.0
                self.words.append(held[1] if isinstance(held, tuple) else held)

    def take(self):
        """(the words since the last call, whether the mouse has been clicked)"""
        news = self.words, self.click
        self.words, self.click = [], False
        return news

    @property
    def names(self):
        """The buttons for ok, back and home, as the newest controller calls them."""
        if not self.pads:
            return "Enter", "Esc", "Windows key"
        name = next(reversed(self.pads.values())).name.lower()
        if any(word in name for word in ("ps3", "ps4", "ps5", "playstation", "dualshock", "dualsense", "sony")):
            return "✕", "○", "PS button"
        return "A", "B", "Xbox button" if "xbox" in name else "home button"

    def close(self):
        self.pads.clear()
        controller.quit()
