"""The arrow of the system, which nobody may see."""

import pygame
import pytest

from camera_wall import gl


def test_the_arrow_of_the_system_is_gone_before_there_is_a_window(monkeypatch):
    """With an arrow that moves while the display is off, the graphics driver of the Raspberry Pi crashes in the kernel."""
    seen = []

    def stop(*_size, **_more):
        seen.append(pygame.mouse.get_visible())
        raise RuntimeError("no window here")
    monkeypatch.setattr(pygame.display, "set_mode", stop)
    pygame.display.init()
    pygame.mouse.set_visible(True)
    with pytest.raises(RuntimeError):
        gl.open_context(64, 64, hidden=True)
    assert seen == [False]
