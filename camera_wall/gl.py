"""A small OpenGL ES 2.0 binding.

Only the calls the renderer needs are bound. On the Pi they come from
libGLESv2. On a Windows workstation the same ES 2.0 context is available from
the desktop driver, so the home screen can be developed and tested off the device.
"""

import ctypes as C
import sys

import pygame

TRIANGLES, TRIANGLE_STRIP = 4, 5
FLOAT, UNSIGNED_BYTE, UNSIGNED_SHORT = 0x1406, 0x1401, 0x1403
ARRAY_BUFFER, ELEMENT_ARRAY_BUFFER, STATIC_DRAW, STREAM_DRAW = 0x8892, 0x8893, 0x88E4, 0x88E0
TEXTURE_2D, TEXTURE0, RGB, RGBA, LUMINANCE, LUMINANCE_ALPHA = 0x0DE1, 0x84C0, 0x1907, 0x1908, 0x1909, 0x190A
MAG_FILTER, MIN_FILTER, WRAP_S, WRAP_T = 0x2800, 0x2801, 0x2802, 0x2803
NEAREST, LINEAR, LINEAR_MIPMAP_NEAREST, CLAMP, REPEAT = 0x2600, 0x2601, 0x2701, 0x812F, 0x2901
FRAMEBUFFER, COLOR_ATTACHMENT0, FRAMEBUFFER_COMPLETE = 0x8D40, 0x8CE0, 0x8CD5
BLEND, ONE, ONE_MINUS_SRC_ALPHA, COLOR_BUFFER_BIT = 0x0BE2, 1, 0x0303, 0x4000
VERTEX_SHADER, FRAGMENT_SHADER, COMPILE_STATUS, LINK_STATUS = 0x8B31, 0x8B30, 0x8B81, 0x8B82
FRAMEBUFFER_SRGB = 0x8DB9
UNPACK_ALIGNMENT, PACK_ALIGNMENT, RENDERER, EXTENSIONS = 0x0CF5, 0x0D05, 0x1F01, 0x1F03

_e, _i, _u, _f, _p, _b = C.c_uint, C.c_int, C.c_uint, C.c_float, C.c_void_p, C.c_ubyte
_uptr, _iptr = C.POINTER(C.c_uint), C.POINTER(C.c_int)

_SIGNATURES = {
    "glGetString": (C.c_char_p, _e), "glGetError": (_e,), "glViewport": (None, _i, _i, _i, _i),
    "glClearColor": (None, _f, _f, _f, _f), "glClear": (None, _u),
    "glEnable": (None, _e), "glDisable": (None, _e), "glBlendFunc": (None, _e, _e),
    "glPixelStorei": (None, _e, _i), "glReadPixels": (None, _i, _i, _i, _i, _e, _e, _p),
    "glGenTextures": (None, _i, _uptr), "glDeleteTextures": (None, _i, _uptr), "glBindTexture": (None, _e, _u),
    "glTexParameteri": (None, _e, _e, _i),
    "glTexImage2D": (None, _e, _i, _i, _i, _i, _i, _e, _e, _p),
    "glTexSubImage2D": (None, _e, _i, _i, _i, _i, _i, _e, _e, _p),
    "glDrawArrays": (None, _e, _i, _i), "glDrawElements": (None, _e, _i, _e, _p),
    "glActiveTexture": (None, _e), "glGenerateMipmap": (None, _e),
    "glGenBuffers": (None, _i, _uptr), "glBindBuffer": (None, _e, _u),
    "glBufferData": (None, _e, C.c_ssize_t, _p, _e),
    "glGenFramebuffers": (None, _i, _uptr), "glBindFramebuffer": (None, _e, _u),
    "glDeleteFramebuffers": (None, _i, _uptr),
    "glFramebufferTexture2D": (None, _e, _e, _e, _u, _i), "glCheckFramebufferStatus": (_e, _e),
    "glCreateShader": (_u, _e), "glShaderSource": (None, _u, _i, C.POINTER(C.c_char_p), _iptr),
    "glCompileShader": (None, _u), "glGetShaderiv": (None, _u, _e, _iptr),
    "glGetShaderInfoLog": (None, _u, _i, _iptr, C.c_char_p), "glDeleteShader": (None, _u),
    "glCreateProgram": (_u,), "glAttachShader": (None, _u, _u), "glLinkProgram": (None, _u),
    "glGetProgramiv": (None, _u, _e, _iptr), "glGetProgramInfoLog": (None, _u, _i, _iptr, C.c_char_p),
    "glUseProgram": (None, _u), "glBindAttribLocation": (None, _u, _u, C.c_char_p),
    "glGetUniformLocation": (_i, _u, C.c_char_p),
    "glUniform1i": (None, _i, _i), "glUniform1f": (None, _i, _f), "glUniform2f": (None, _i, _f, _f),
    "glUniform3f": (None, _i, _f, _f, _f), "glUniform4f": (None, _i, _f, _f, _f, _f),
    "glUniform4fv": (None, _i, _i, _p), "glUniformMatrix4fv": (None, _i, _i, _b, _p), "glDeleteProgram": (None, _u),
    "glEnableVertexAttribArray": (None, _u), "glDisableVertexAttribArray": (None, _u),
    "glVertexAttribPointer": (None, _u, _i, _e, _b, _i, _p),
}


class GLError(RuntimeError):
    """The context, a shader or a framebuffer is unusable."""


class GLES2:
    """Bound entry points of the current context, as attributes."""

    def __init__(self):
        windows = sys.platform == "win32"
        if windows:
            library = C.WinDLL("opengl32")
            library.wglGetProcAddress.restype = C.c_void_p
            library.wglGetProcAddress.argtypes = [C.c_char_p]
            factory = C.WINFUNCTYPE
        else:
            library = C.CDLL("libGLESv2.so.2")
        for name, (result, *arguments) in _SIGNATURES.items():
            address = library.wglGetProcAddress(name.encode()) if windows else None
            if address:
                function = factory(result, *arguments)(address)
            else:
                function = getattr(library, name, None)
                if function is None:
                    raise GLError(f"{name} is not available")
                function.restype, function.argtypes = result, arguments
            setattr(self, name, function)
        if not self.glGetString(RENDERER):
            raise GLError("no OpenGL ES context is current")

    def one(self, generator):
        """Create a single texture, buffer or framebuffer name."""
        name = C.c_uint()
        generator(1, C.byref(name))
        return name.value


def open_context(width, height, *, hidden=False, vsync=True):
    """Create the ES 2.0 window and return its bound entry points."""
    if not pygame.display.get_init():
        pygame.display.init()
    # Before the window: SDL shows an arrow with it, and moves it. On a display that is still off, because the app
    # before us has crashed, that crashes the graphics driver of the Raspberry Pi, and only the plug helps then.
    pygame.mouse.set_visible(False)
    for key, value in (
        (pygame.GL_CONTEXT_PROFILE_MASK, pygame.GL_CONTEXT_PROFILE_ES),
        (pygame.GL_CONTEXT_MAJOR_VERSION, 2),
        (pygame.GL_CONTEXT_MINOR_VERSION, 0),
        (pygame.GL_DEPTH_SIZE, 0),
        (pygame.GL_STENCIL_SIZE, 0),
    ):
        pygame.display.gl_set_attribute(key, value)
    flags = pygame.OPENGL | pygame.DOUBLEBUF
    if hidden:
        flags |= pygame.HIDDEN
    elif pygame.display.get_driver().lower() == "kmsdrm":
        flags |= pygame.FULLSCREEN
    pygame.display.set_mode((width, height), flags, vsync=int(vsync))
    entry_points = GLES2()
    if sys.platform == "win32":
        # Some desktop drivers gamma-encode the ES window. The Pi does not.
        entry_points.glDisable(FRAMEBUFFER_SRGB)
        entry_points.glGetError()
    return entry_points
