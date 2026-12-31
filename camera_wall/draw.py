"""Draws videos, images, round plates and text with OpenGL ES 2, in one coordinate system of 1280 x 720.

Every call adds a quad to one buffer. Quads that follow each other with the same
image share a draw call, and everything goes to the graphics chip at the end.
Text has the resolution of the display, which is usually finer.
"""

from collections import OrderedDict
import ctypes as C
import logging
from pathlib import Path
import struct

import numpy as np
import pygame

from . import gl as G

log = logging.getLogger(__name__)

W, H = 1280, 720
MOST_WIDE = 1920        # a display with more pixels than that would only cost time
ASSETS = Path(__file__).resolve().parent / "assets"
MOST = 2000             # quads in a frame
_QUAD = struct.Struct("<" + "4f4B" * 4)
_VERTEX = """
attribute vec2 a_pos; attribute vec2 a_uv; attribute vec4 a_rgba; varying vec2 uv; varying vec4 rgba;
void main() { uv = a_uv; rgba = a_rgba; gl_Position = vec4(a_pos.x / 640.0 - 1.0, 1.0 - a_pos.y / 360.0, 0.0, 1.0); }
"""
_FRAGMENT = """
precision mediump float; varying vec2 uv; varying vec4 rgba; uniform sampler2D t0;
void main() { gl_FragColor = texture2D(t0, uv) * rgba; }
"""


_VIDEO_VERTEX = """
attribute vec2 a_pos; attribute vec2 a_uv; varying vec2 uv;
void main() { uv = a_uv; gl_Position = vec4(a_pos.x / 640.0 - 1.0, 1.0 - a_pos.y / 360.0, 0.0, 1.0); }
"""
_VIDEO_FRAGMENT = """
precision mediump float; varying vec2 uv; uniform sampler2D t0, t1, t2; uniform vec4 part; uniform vec3 range; uniform vec4 mix_; uniform vec2 look;
void main() {
  float y = (texture2D(t0, vec2(min(uv.x * part.x, part.y), uv.y)).r - range.x) * range.y;
  vec2 c = COLOR; c = (c - 0.502) * range.z;
  vec3 rgb = vec3(y + mix_.x * c.y, y - mix_.y * c.x - mix_.z * c.y, y + mix_.w * c.x);
  gl_FragColor = vec4(mix(rgb, vec3(y), look.x) * look.y, 1.0);
}
"""
_PLANES = "vec2(texture2D(t1, vec2(min(uv.x * part.z, part.w), uv.y)).r, texture2D(t2, vec2(min(uv.x * part.z, part.w), uv.y)).r)"
_PAIRS = "texture2D(t1, vec2(min(uv.x * part.z, part.w), uv.y)).ra"
# How much red and blue are in the colors of a video: (red from v, green from u, green from v, blue from u)
OLD, NEW = (1.402, 0.3441, 0.7141, 1.772), (1.5748, 0.1873, 0.4681, 1.8556)


def covers(word):
    """How much of each pixel the letters cover, from 0 to 255. array_alpha of pygame takes ten times as long, and a new page has many words at once."""
    try:
        return pygame.surfarray.pixels_alpha(word).T.copy()
    except ValueError:      # without an alpha of its own
        return pygame.surfarray.array_alpha(word).T


class Video:
    """The newest picture of a video, in the three parts that a decoder delivers."""

    def __init__(self, pen):
        self.pen, self.shape, self.names, self.size, self.facts = pen, None, [], (0, 0), None

    def take(self, frame):
        """``frame`` of PyAV, in the format yuv420p, yuvj420p or nv12."""
        gl, planes = self.pen.gl, list(frame.planes)
        kinds = [(G.LUMINANCE, 1)] * 3 if len(planes) == 3 else [(G.LUMINANCE, 1), (G.LUMINANCE_ALPHA, 2)]
        # The rows of a decoder are wider than the picture. All of that goes over, and the shader leaves the rest away.
        shape = [(plane.line_size // size, plane.height, kind) for plane, (kind, size) in zip(planes, kinds, strict=True)]
        fresh = shape != self.shape
        if fresh:
            self.close()
            self.shape, self.names = shape, [gl.one(gl.glGenTextures) for _ in shape]
        for plane, name, (width, height, kind) in zip(planes, self.names, shape, strict=True):
            gl.glBindTexture(G.TEXTURE_2D, name)
            if fresh:
                for key, value in (G.MIN_FILTER, G.LINEAR), (G.MAG_FILTER, G.LINEAR), (G.WRAP_S, G.CLAMP), (G.WRAP_T, G.CLAMP):
                    gl.glTexParameteri(G.TEXTURE_2D, key, value)
                gl.glTexImage2D(G.TEXTURE_2D, 0, kind, width, height, 0, kind, G.UNSIGNED_BYTE, C.c_void_p(plane.buffer_ptr))
            else:
                gl.glTexSubImage2D(G.TEXTURE_2D, 0, 0, 0, width, height, kind, G.UNSIGNED_BYTE, C.c_void_p(plane.buffer_ptr))
        self.size = frame.width, frame.height
        full = frame.format.name.startswith("yuvj") or int(frame.color_range) == 2
        self.facts = (
            tuple(part for (width, _, _), wide in zip(shape[:2], (frame.width, (frame.width + 1) // 2), strict=True) for part in (wide / width, (wide - 0.5) / width)),
            (0.0, 1.0, 1.0) if full else (16 / 255, 255 / 219, 255 / 224),
            NEW if int(frame.colorspace) == 1 or int(frame.colorspace) == 2 and frame.height >= 720 else OLD,
        )

    def close(self):
        for name in self.names:
            self.pen.gl.glDeleteTextures(1, C.byref(C.c_uint(name)))
        self.shape, self.names = None, []


class Image:
    """A picture on the graphics chip."""

    def __init__(self, gl, pixels, *, smooth=True):
        """``pixels``: premultiplied RGBA, or (height, width) of white with this opacity."""
        if pixels.ndim == 2:
            pixels = (pixels.astype(np.uint32, order="C") * 0x01010101).view(np.uint8).reshape(*pixels.shape, 4)       # much faster than np.repeat, and every word goes this way
        pixels = np.ascontiguousarray(pixels, np.uint8)
        self.height, self.width = pixels.shape[:2]
        self.name = gl.one(gl.glGenTextures)
        gl.glBindTexture(G.TEXTURE_2D, self.name)
        for key, value in ((G.MIN_FILTER, G.LINEAR_MIPMAP_NEAREST if smooth else G.NEAREST), (G.MAG_FILTER, G.LINEAR if smooth else G.NEAREST),
                           (G.WRAP_S, G.CLAMP), (G.WRAP_T, G.CLAMP)):
            gl.glTexParameteri(G.TEXTURE_2D, key, value)
        gl.glTexImage2D(G.TEXTURE_2D, 0, G.RGBA, self.width, self.height, 0, G.RGBA, G.UNSIGNED_BYTE, pixels.ctypes.data_as(C.c_void_p))
        if smooth:
            gl.glGenerateMipmap(G.TEXTURE_2D)


def far(width, height, box_w, box_h, radius):
    """How far every pixel of an image is from the edge of a box with round corners in its middle. Negative inside."""
    y, x = np.mgrid[:height, :width].astype(np.float32)
    x, y = np.abs(x + 0.5 - width / 2) - box_w / 2 + radius, np.abs(y + 0.5 - height / 2) - box_h / 2 + radius
    return np.hypot(np.maximum(x, 0), np.maximum(y, 0)) + np.minimum(np.maximum(x, y), 0) - radius


def ring(width, height, radius, thick, glow):
    """A frame around a box, and its shine, from 0 to 255. Only one corner is worked out, the rest repeats it: the whole of a line of a
    list took a fifth of a second."""
    much, side = int(glow + thick) + 2, radius + 1      # what is outside the box, and how far a corner goes into it
    wide, high = width + 2 * much, height + 2 * much
    out = far(2 * (much + side), 2 * (much + side), 2 * side, 2 * side, radius)[:min(much + side, (high + 1) // 2), :min(much + side, (wide + 1) // 2)]
    line = np.clip(out + 0.5, 0, 1) * np.clip(thick + 0.5 - out, 0, 1)
    shine = np.clip(out + 0.5, 0, 1) * np.exp(-np.maximum(out - thick, 0) / glow * 3) * 0.45 * np.clip((much - out) / 4, 0, 1)
    part = (np.maximum(line, shine) * 255).astype(np.uint8)
    part = np.pad(part, ((0, (high + 1) // 2 - part.shape[0]), (0, (wide + 1) // 2 - part.shape[1])), mode="edge")
    part = np.vstack((part, part[:high // 2][::-1]))
    return np.hstack((part, part[:, :wide // 2][:, ::-1]))


def size_of_display():
    """Pixels to draw. A 4K television makes the rest itself."""
    pygame.display.init()
    width, height = pygame.display.get_desktop_sizes()[0]
    return (width, height) if 0 < width <= MOST_WIDE else (MOST_WIDE, MOST_WIDE * 9 // 16)


class Pen:
    """Owns the window. ``begin``, any number of drawings, ``finish``."""

    def __init__(self, size=None, *, hidden=False):
        self.size = size or (size_of_display() if not hidden else (W, H))
        self.gl = gl = G.open_context(*self.size, hidden=hidden)
        self.scale = min(self.size[0] / W, self.size[1] / H)    # pixels of the display for one of ours
        log.info("renderer: %s", gl.glGetString(G.RENDERER).decode(errors="replace"))
        self._program = self._build(_VERTEX, _FRAGMENT)
        gl.glUseProgram(self._program)
        self._quads, self._used, self._runs = bytearray(MOST * _QUAD.size), 0, []
        self._videos, self._corners = {}, gl.one(gl.glGenBuffers)
        self._vertices, order = gl.one(gl.glGenBuffers), np.arange(MOST)[:, None] * 4 + np.array([0, 1, 2, 2, 1, 3])
        order = np.ascontiguousarray(order.astype(np.uint16).ravel())
        gl.glBindBuffer(G.ELEMENT_ARRAY_BUFFER, gl.one(gl.glGenBuffers))
        gl.glBufferData(G.ELEMENT_ARRAY_BUFFER, order.nbytes, order.ctypes.data_as(C.c_void_p), G.STATIC_DRAW)
        gl.glPixelStorei(G.UNPACK_ALIGNMENT, 1)
        gl.glPixelStorei(G.PACK_ALIGNMENT, 1)
        gl.glEnable(G.BLEND)
        gl.glBlendFunc(G.ONE, G.ONE_MINUS_SRC_ALPHA)
        pygame.font.init()
        self._fonts, self._words, self._rings = {}, OrderedDict(), {}
        self._white = self.image(np.full((4, 4), 255, np.uint8))
        self._disc = self.image((np.clip(0.5 - far(128, 128, 126, 126, 63), 0, 1) * 255).astype(np.uint8))

    def _build(self, vertex, fragment):
        gl, program = self.gl, self.gl.glCreateProgram()
        for kind, source in (G.VERTEX_SHADER, vertex), (G.FRAGMENT_SHADER, fragment):
            shader = gl.glCreateShader(kind)
            gl.glShaderSource(shader, 1, C.byref(C.c_char_p(source.strip().encode())), None)
            gl.glCompileShader(shader)
            gl.glAttachShader(program, shader)
        for index, name in enumerate((b"a_pos", b"a_uv", b"a_rgba")):
            gl.glBindAttribLocation(program, index, name)
        gl.glLinkProgram(program)
        good = C.c_int()
        gl.glGetProgramiv(program, G.LINK_STATUS, C.byref(good))
        if not good.value:
            raise G.GLError("the shader cannot be built")
        return program

    def image(self, pixels, **options):
        return Image(self.gl, pixels, **options)

    def forget(self, image):
        self.gl.glDeleteTextures(1, C.byref(C.c_uint(image.name)))

    # -- a frame ---------------------------------------------------------------------
    def begin(self, color):
        self._used, self._runs = 0, []
        # The same shape on every display. What is left over at the sides stays empty.
        width, height = pygame.display.get_window_size()
        w, h = round(W * self.scale), round(H * self.scale)
        self.gl.glViewport((width - w) // 2, (height - h) // 2, w, h)
        self.gl.glClearColor(*(c / 255 for c in color), 1.0)
        self.gl.glClear(G.COLOR_BUFFER_BIT)

    def _add(self, image, x0, y0, x1, y1, colors, u0=0.0, v0=0.0, u1=1.0, v1=1.0):
        if self._used == MOST:
            return
        a, b, c, d = colors
        _QUAD.pack_into(self._quads, self._used * _QUAD.size, x0, y0, u0, v0, *a, x1, y0, u1, v0, *b, x0, y1, u0, v1, *c, x1, y1, u1, v1, *d)
        if self._runs and self._runs[-1][0] == image.name:
            self._runs[-1][2] += 1
        else:
            self._runs.append([image.name, self._used, 1])
        self._used += 1

    def flush(self):
        """Draw what has been collected so far."""
        if not self._used:
            return
        gl = self.gl
        gl.glUseProgram(self._program)
        gl.glActiveTexture(G.TEXTURE0)
        gl.glBindBuffer(G.ARRAY_BUFFER, self._vertices)
        gl.glBufferData(G.ARRAY_BUFFER, self._used * _QUAD.size, (C.c_char * len(self._quads)).from_buffer(self._quads), G.STREAM_DRAW)
        for index, (count, kind, normal, start) in enumerate(((2, G.FLOAT, 0, None), (2, G.FLOAT, 0, 8), (4, G.UNSIGNED_BYTE, 1, 16))):
            gl.glEnableVertexAttribArray(index)
            gl.glVertexAttribPointer(index, count, kind, normal, 20, start)
        for name, first, count in self._runs:
            gl.glBindTexture(G.TEXTURE_2D, name)
            gl.glDrawElements(G.TRIANGLES, count * 6, G.UNSIGNED_SHORT, first * 12)
        self._used, self._runs = 0, []

    def finish(self):
        self.flush()
        pygame.display.flip()

    def screenshot(self):
        """The frame so far, as RGB, before ``finish``."""
        self.flush()
        width, height = pygame.display.get_window_size()
        pixels = np.zeros((height, width, 4), np.uint8)
        self.gl.glReadPixels(0, 0, width, height, G.RGBA, G.UNSIGNED_BYTE, pixels.ctypes.data_as(C.c_void_p))
        return pixels[::-1, :, :3].copy()

    # -- videos ------------------------------------------------------------------------
    def video(self, video, x, y, w, h, *, gray=0.0, light=1.0):
        """Draw the newest picture of a video around its center."""
        if not video.names:
            return
        self.flush()
        gl = self.gl
        pairs = len(video.names) == 2
        if pairs not in self._videos:
            program = self._build(_VIDEO_VERTEX, _VIDEO_FRAGMENT.replace("COLOR", _PAIRS if pairs else _PLANES))
            gl.glUseProgram(program)
            for number in range(3):
                gl.glUniform1i(gl.glGetUniformLocation(program, f"t{number}".encode()), number)
            self._videos[pairs] = program, [gl.glGetUniformLocation(program, name) for name in (b"part", b"range", b"mix_", b"look")]
        program, (part, reach, mix, look) = self._videos[pairs]
        gl.glUseProgram(program)
        parts, reaches, colors = video.facts
        gl.glUniform4f(part, *parts)
        gl.glUniform3f(reach, *reaches)
        gl.glUniform4f(mix, *colors)
        gl.glUniform2f(look, gray, light)
        for number, name in enumerate(video.names):
            gl.glActiveTexture(G.TEXTURE0 + number)
            gl.glBindTexture(G.TEXTURE_2D, name)
        gl.glActiveTexture(G.TEXTURE0)
        x0, y0, x1, y1 = x - w / 2, y - h / 2, x + w / 2, y + h / 2
        corners = np.array([x0, y0, 0, 0, x1, y0, 1, 0, x0, y1, 0, 1, x1, y1, 1, 1], np.float32)
        gl.glBindBuffer(G.ARRAY_BUFFER, self._corners)
        gl.glBufferData(G.ARRAY_BUFFER, corners.nbytes, corners.ctypes.data_as(C.c_void_p), G.STREAM_DRAW)
        gl.glDisableVertexAttribArray(2)
        for index in range(2):
            gl.glEnableVertexAttribArray(index)
            gl.glVertexAttribPointer(index, 2, G.FLOAT, 0, 16, index * 8)
        gl.glDrawArrays(G.TRIANGLE_STRIP, 0, 4)

    # -- drawings ----------------------------------------------------------------------
    @staticmethod
    def _tint(color, alpha):
        a = max(0.0, min(1.0, alpha))
        return *(int(c * a) for c in color), int(255 * a)

    def draw(self, image, x, y, w, h, *, color=(255, 255, 255), alpha=1.0):
        """Draw an image around its center."""
        self._add(image, x - w / 2, y - h / 2, x + w / 2, y + h / 2, (self._tint(color, alpha),) * 4)

    def rect(self, x, y, w, h, color, alpha=1.0):
        """Fill an area. x and y are its upper left corner."""
        self._add(self._white, x, y, x + w, y + h, (self._tint(color, alpha),) * 4)

    def plate(self, x, y, w, h, radius, color, alpha=1.0):
        """Fill a box with round corners around its center."""
        tint, r = (self._tint(color, alpha),) * 4, min(radius, w / 2, h / 2)
        xs, ys, at = (x - w / 2, x - w / 2 + r, x + w / 2 - r, x + w / 2), (y - h / 2, y - h / 2 + r, y + h / 2 - r, y + h / 2), (0.0, 0.5, 0.5, 1.0)
        for row in range(3):
            for column in range(3):
                if xs[column + 1] > xs[column] and ys[row + 1] > ys[row]:
                    self._add(self._disc, xs[column], ys[row], xs[column + 1], ys[row + 1], tint, at[column], at[row], at[column + 1], at[row + 1])

    def ring(self, x, y, w, h, radius, colors, alpha=1.0, thick=6.0, glow=14.0):
        """A frame around a box, with a color for each corner."""
        s = self.scale
        key = round(w * s), round(h * s), round(radius * s), thick * s, glow * s
        image = self._rings.get(key)
        if image is None:
            if len(self._rings) > 40:  # every camera has its own, as long as the wall stays as it is
                self.forget(self._rings.pop(next(iter(self._rings))))
            image = self._rings[key] = self.image(ring(*key))
        w, h = image.width / s, image.height / s
        self._add(image, x - w / 2, y - h / 2, x + w / 2, y + h / 2, [self._tint(color, alpha) for color in colors])

    # -- text ----------------------------------------------------------------------------
    def _word(self, text, size, bold):
        size = max(8, round(size * self.scale))
        key = text, size, bold
        image = self._words.get(key)
        if image is None:
            if (size, bold) not in self._fonts:
                self._fonts[size, bold] = pygame.font.Font(str(ASSETS / f"MPLUS1p-{'Bold' if bold else 'Medium'}.ttf"), size)
            alpha = covers(self._fonts[size, bold].render(text, True, (255, 255, 255)))
            image = self._words[key] = self.image(np.pad(alpha, 1))
            if len(self._words) > 120:
                _, old = self._words.popitem(last=False)
                self.forget(old)
        else:
            self._words.move_to_end(key)
        return image

    def width(self, text, size, *, bold=False):
        return self._word(text, size, bold).width / self.scale if text else 0

    def text(self, text, x, y, size, color, *, align=0.5, bold=False, alpha=1.0, fit=None):
        """Draw text around y. ``align`` 0 puts its left edge at x, 1 its right edge. ``fit`` is the most it may be wide."""
        if not text or alpha <= 0:
            return
        image, s = self._word(text, size, bold), self.scale
        w, h = image.width / s, image.height / s
        if fit and w > fit:
            w, h = fit, h * fit / w
        # On whole pixels, so that the letters stay sharp.
        left, top = round((x - w * align) * s) / s, round((y - h / 2) * s) / s
        self._add(image, left, top, left + w, top + h, (self._tint(color, alpha),) * 4)

    def close(self):
        """Give the display back, so that another program can have it."""
        pygame.font.quit()
        pygame.display.quit()
