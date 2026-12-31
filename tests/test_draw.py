"""What is drawn of our own."""

import numpy as np
import pygame
import pytest

from camera_wall import draw


@pytest.mark.parametrize(("width", "height", "radius"), [(1770, 132, 24), (144, 144, 72), (91, 60, 20), (60, 91, 30)])
def test_a_frame_from_one_corner_is_the_whole_frame(width, height, radius):
    """Only one corner is worked out. The rest has to be what one gets for the whole box."""
    thick, glow = 6.0, 13.5
    much = int(glow + thick) + 2
    out = draw.far(width + 2 * much, height + 2 * much, width, height, radius)
    line = np.clip(out + 0.5, 0, 1) * np.clip(thick + 0.5 - out, 0, 1)
    shine = np.clip(out + 0.5, 0, 1) * np.exp(-np.maximum(out - thick, 0) / glow * 3) * 0.45 * np.clip((much - out) / 4, 0, 1)
    whole, quick = (np.maximum(line, shine) * 255).astype(np.uint8), draw.ring(width, height, radius, thick, glow)
    assert quick.shape == whole.shape and quick.max() > 200
    assert np.abs(quick.astype(int) - whole).max() <= 1


@pytest.mark.parametrize("text", ["Radio Paradise", "\u00c4gypt, 7", " ", "i", ""])
def test_words_look_as_pygame_has_them(text):
    pygame.font.init()
    word = pygame.font.Font(None, 31).render(text, True, (255, 255, 255))
    assert np.array_equal(draw.covers(word), pygame.surfarray.array_alpha(word).T)
