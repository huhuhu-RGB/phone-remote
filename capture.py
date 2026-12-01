# -*- coding: utf-8 -*-
"""Screen capture (DXGI via dxcam, fallback mss) + JPEG encoding (simplejpeg, fallback Pillow)."""
from __future__ import annotations

import ctypes
import io
from ctypes import wintypes

import numpy as np
from PIL import Image

try:
    import dxcam  # type: ignore
except Exception:  # pragma: no cover
    dxcam = None
try:
    import mss  # type: ignore
except Exception:  # pragma: no cover
    mss = None
try:
    import simplejpeg  # type: ignore
except Exception:  # pragma: no cover
    simplejpeg = None

user32 = ctypes.WinDLL("user32", use_last_error=True)


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


def cursor_pos() -> tuple[int, int]:
    p = POINT()
    if user32.GetCursorPos(ctypes.byref(p)):
        return int(p.x), int(p.y)
    return 0, 0


def primary_size() -> tuple[int, int]:
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


class Capturer:
    """Grabs the primary display as BGR numpy arrays."""

    def __init__(self) -> None:
        self.backend = "pil"
        self._cam = None
        self._sct = None
        self._mon = None
        if dxcam is not None:
            try:
                self._cam = dxcam.create(output_idx=0, output_color="BGR", processor_backend="numpy")
                if self._cam.grab(new_frame_only=False) is None:
                    self._cam = None
                else:
                    self.backend = "dxcam"
            except Exception:
                self._cam = None
        if self._cam is None and mss is not None:
            try:
                self._sct = mss.mss()
                self._mon = self._sct.monitors[1]
                self.backend = "mss"
            except Exception:
                self._sct = None

    def grab_bgr(self):
        if self._cam is not None:
            frame = self._cam.grab(new_frame_only=False)
            if frame is not None:
                return frame
        if self._sct is not None:
            shot = self._sct.grab(self._mon)
            arr = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)
            return np.ascontiguousarray(arr[:, :, :3])
        from PIL import ImageGrab

        img = ImageGrab.grab()
        return np.ascontiguousarray(np.asarray(img)[:, :, ::-1])

    def grab(self) -> Image.Image:
        return Image.fromarray(self.grab_bgr()[:, :, ::-1])


def encode_bgr(frame, max_width: int = 1280, quality: int = 52) -> tuple[bytes, tuple[int, int]]:
    """Downscale by integer stride and JPEG-encode a BGR array."""
    h, w = frame.shape[:2]
    step = 1
    if max_width and w > max_width:
        step = max(1, int(round(w / float(max_width))))
    small = np.ascontiguousarray(frame[::step, ::step])
    h2, w2 = small.shape[:2]
    if h2 % 2:
        h2 -= 1
    if w2 % 2:
        w2 -= 1
    if (h2, w2) != small.shape[:2]:
        small = np.ascontiguousarray(small[:h2, :w2])
    q = max(10, min(90, int(quality)))
    if simplejpeg is not None:
        data = simplejpeg.encode_jpeg(small, quality=q, colorspace="bgr", colorsubsampling="420")
    else:
        img = Image.fromarray(small[:, :, ::-1])
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=q, subsampling=2)
        data = buf.getvalue()
    return data, (w2, h2)
