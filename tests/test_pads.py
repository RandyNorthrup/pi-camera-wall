"""Controllers that come and go."""

from types import SimpleNamespace

import pygame

from camera_wall import pads


def test_a_controller_that_goes_away_is_closed(monkeypatch):
    closed = []

    def plug(index):
        pad = SimpleNamespace(name="Pad", as_joystick=lambda: SimpleNamespace(get_instance_id=lambda: index + 7))
        pad.quit = lambda: closed.append(pad)
        return pad

    monkeypatch.setattr(pads.controller, "Controller", plug)
    here = pads.Pads()
    for _ in range(2):      # SDL tells about those that were there at the start twice
        here.handle(SimpleNamespace(type=pygame.CONTROLLERDEVICEADDED, device_index=0))
    used = here.pads[7]
    assert len(closed) == 1 and closed[0] is not used
    here.handle(SimpleNamespace(type=pygame.CONTROLLERDEVICEREMOVED, instance_id=7))
    here.handle(SimpleNamespace(type=pygame.CONTROLLERDEVICEREMOVED, instance_id=99))
    assert not here.pads and len(closed) == 2 and closed[1] is used, "otherwise its file stays open for good"
