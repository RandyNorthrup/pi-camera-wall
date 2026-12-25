"""Draws docs/cover.jpg, the tile on the home screen."""

import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
S = 2048                # four times the size, for smooth edges
SCENES = (("#0f4c75", "#3fc1c9"), ("#1b262c", "#0f7ea8"), ("#132a4a", "#5c7cfa"), ("#0b3d4f", "#2ec4b6"), ("#10243f", "#3a86ff"), ("#0d3b3e", "#4cc9f0"), ("#14213d", "#4895ef"), ("#0a2f44", "#48bfe3"), ("#102542", "#64dfdf"))


def ramp(size, top, bottom):
    strip = Image.new("RGB", (1, 2))
    strip.putpixel((0, 0), top)
    strip.putpixel((0, 1), bottom)
    return strip.resize(size, Image.Resampling.BICUBIC, (0, 0.5, 1, 1.5))


def color(text):
    return tuple(int(text[at:at + 2], 16) for at in (1, 3, 5))


def scene(number, size):
    """A quiet place at night: sky, buildings, a road and lights."""
    dark, light = (color(text) for text in SCENES[number])
    image = ramp((size, size), dark, light)
    draw, horizon = ImageDraw.Draw(image), size * (0.55 + 0.05 * math.sin(number * 2.3))
    for part in range(7):
        high = size * (0.12 + 0.2 * abs(math.sin(number * 5.1 + part * 1.9)))
        x = part * size / 6 - size * 0.08
        draw.rectangle((x, horizon - high, x + size / 6 - size * 0.02, horizon), tuple(round(c * 0.55) for c in dark))
        for row in range(int(high / (size * 0.06))):
            if (number * 7 + part * 3 + row * 5) % 4 == 0:
                draw.rectangle((x + size * 0.05, horizon - high + size * (0.02 + row * 0.06), x + size * 0.08, horizon - high + size * (0.045 + row * 0.06)), (255, 214, 130))
    draw.polygon((0, horizon, size, horizon, size, size, 0, size), tuple(round(c * 0.4) for c in dark))
    middle = size * (0.35 + 0.3 * ((number * 0.37) % 1))
    draw.polygon((middle - size * 0.03, horizon, middle + size * 0.03, horizon, size * 0.95, size, size * 0.05, size), tuple(round(c * 0.62) for c in dark))
    return image


def main():
    cover, cell, gap = Image.new("RGB", (S, S), (6, 9, 13)), S // 3, 20
    for number in range(9):
        cover.paste(scene(number, cell - gap), (number % 3 * cell + gap // 2, number // 3 * cell + gap // 2))
    # Darker towards the edges and below, so that camera and name stand out.
    shade = Image.radial_gradient("L").resize((S, S)).point(lambda v: 20 + v * 0.4)
    cover = Image.composite(Image.new("RGB", (S, S), (4, 7, 12)), cover, shade)

    glow = Image.new("L", (S, S))
    ImageDraw.Draw(glow).ellipse((560, 270, 1488, 1198), fill=150)
    cover = ImageChops.add(cover, Image.composite(Image.new("RGB", (S, S), (0, 90, 130)), Image.new("RGB", (S, S)), glow.filter(ImageFilter.GaussianBlur(150))))
    x, y = S // 2, 734

    def disc(radius, top, bottom, dx=0, dy=0):
        mask = Image.new("L", (S, S))
        ImageDraw.Draw(mask).ellipse((x + dx - radius, y + dy - radius, x + dx + radius, y + dy + radius), fill=255)
        side = round(radius * 2) + 4
        layer = Image.new("RGB", (S, S))
        layer.paste(ramp((side, side), color(top), color(bottom)), (round(x + dx - radius), round(y + dy - radius)))
        cover.paste(layer, mask=mask)

    shadow = Image.new("L", (S, S))
    ImageDraw.Draw(shadow).ellipse((x - 440, y - 380, x + 440, y + 500), fill=170)
    cover.paste((0, 0, 0), mask=shadow.filter(ImageFilter.GaussianBlur(60)))
    disc(430, "#ffffff", "#b9c4cf")
    disc(396, "#dfe6ec", "#f6f8fa")
    disc(318, "#1c232b", "#05070a")
    disc(300, "#0a0d11", "#232c36")
    disc(214, "#12222e", "#0b3e57")
    disc(196, "#04121b", "#0a6a92")
    disc(128, "#02080d", "#0c9ccc")
    disc(72, "#010305", "#04202c")
    shine = Image.new("L", (S, S))
    ImageDraw.Draw(shine).ellipse((x - 235, y - 250, x + 20, y - 60), fill=150)
    cover.paste((190, 235, 255), mask=shine.filter(ImageFilter.GaussianBlur(26)))
    disc(24, "#ffffff", "#d8f4ff", 74, 82)
    disc(17, "#ff5a4f", "#c61f16", 0, 356)

    font = ImageFont.truetype(str(ROOT / "camera_wall/assets/MPLUS1p-Bold.ttf"), 262)
    name = Image.new("L", (S, S))
    ImageDraw.Draw(name).text((S / 2, 1610), "Camera Wall", 255, font, anchor="mm")
    cover.paste((0, 0, 0), mask=name.filter(ImageFilter.GaussianBlur(36)).point(lambda v: min(255, v * 2)))
    cover.paste((245, 248, 250), mask=name)
    cover.resize((512, 512), Image.Resampling.LANCZOS).save(ROOT / "docs/cover.jpg", quality=92)


if __name__ == "__main__":
    main()
