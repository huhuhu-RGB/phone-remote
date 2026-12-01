# -*- coding: utf-8 -*-
"""Windows input injection via SendInput (ctypes only, no external deps)."""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

_ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

_BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}

DRY = os.environ.get("DRYRUN_INPUT") == "1"
_DRY_LOG: list[str] = []


def _emit(inp: INPUT) -> bool:
    if DRY:
        _DRY_LOG.append(f"type={inp.type} flags={inp.u.mi.dwFlags if inp.type == INPUT_MOUSE else inp.u.ki.dwFlags}")
        if len(_DRY_LOG) > 200:
            del _DRY_LOG[:100]
        return True
    sent = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    return sent == 1


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> bool:
    mi = MOUSEINPUT(int(dx), int(dy), int(data) & 0xFFFFFFFF, flags, 0, 0)
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.u.mi = mi
    return _emit(inp)


def _key(vk: int, down: bool, extended: bool = False, scan: int = 0, unicode: bool = False) -> bool:
    flags = 0
    if not down:
        flags |= KEYEVENTF_KEYUP
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    if unicode:
        flags |= KEYEVENTF_UNICODE
    ki = KEYBDINPUT(vk & 0xFFFF, scan & 0xFFFF, flags, 0, 0)
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki = ki
    return _emit(inp)


def screen_metrics() -> dict:
    g = user32.GetSystemMetrics
    return {
        "vx": g(76), "vy": g(77), "vw": g(78), "vh": g(79),
        "pw": g(0), "ph": g(1),
    }


def move_abs(nx: float, ny: float) -> bool:
    """nx/ny in 0..1 over the whole virtual desktop."""
    nx = min(1.0, max(0.0, float(nx)))
    ny = min(1.0, max(0.0, float(ny)))
    return _mouse(
        MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
        int(round(nx * 65535)),
        int(round(ny * 65535)),
    )


def move_rel(dx: float, dy: float) -> bool:
    return _mouse(MOUSEEVENTF_MOVE, int(round(dx)), int(round(dy)))


def button(name: str, down: bool) -> bool:
    pair = _BUTTONS.get(name)
    if not pair:
        return False
    return _mouse(pair[0] if down else pair[1])


def wheel(delta: int, horizontal: bool = False) -> bool:
    return _mouse(MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL, 0, 0, int(delta))


def text(s: str) -> int:
    """Type unicode text directly (bypasses the PC IME). Returns chars sent."""
    if not s:
        return 0
    count = 0
    for ch in s:
        if ch == "\n":
            key_vk(0x0D, True)
            key_vk(0x0D, False)
            count += 1
            continue
        if ch == "\t":
            key_vk(0x09, True)
            key_vk(0x09, False)
            count += 1
            continue
        raw = ch.encode("utf-16-le", "surrogatepass")
        for i in range(0, len(raw), 2):
            unit = int.from_bytes(raw[i:i + 2], "little")
            _key(0, True, scan=unit, unicode=True)
            _key(0, False, scan=unit, unicode=True)
            count += 1
    return count


_KEYMAP = {
    "KeyA": 0x41, "KeyB": 0x42, "KeyC": 0x43, "KeyD": 0x44, "KeyE": 0x45,
    "KeyF": 0x46, "KeyG": 0x47, "KeyH": 0x48, "KeyI": 0x49, "KeyJ": 0x4A,
    "KeyK": 0x4B, "KeyL": 0x4C, "KeyM": 0x4D, "KeyN": 0x4E, "KeyO": 0x4F,
    "KeyP": 0x50, "KeyQ": 0x51, "KeyR": 0x52, "KeyS": 0x53, "KeyT": 0x54,
    "KeyU": 0x55, "KeyV": 0x56, "KeyW": 0x57, "KeyX": 0x58, "KeyY": 0x59,
    "KeyZ": 0x5A,
    "Digit0": 0x30, "Digit1": 0x31, "Digit2": 0x32, "Digit3": 0x33, "Digit4": 0x34,
    "Digit5": 0x35, "Digit6": 0x36, "Digit7": 0x37, "Digit8": 0x38, "Digit9": 0x39,
    "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73, "F5": 0x74, "F6": 0x75,
    "F7": 0x76, "F8": 0x77, "F9": 0x78, "F10": 0x79, "F11": 0x7A, "F12": 0x7B,
    "Escape": 0x1B, "Tab": 0x09, "CapsLock": 0x14, "Enter": 0x0D, "Space": 0x20,
    "Backspace": 0x08, "Insert": 0x2D, "Delete": 0x2E, "Home": 0x24, "End": 0x23,
    "PageUp": 0x21, "PageDown": 0x22,
    "ArrowLeft": 0x25, "ArrowUp": 0x26, "ArrowRight": 0x27, "ArrowDown": 0x28,
    "ControlLeft": 0xA2, "ControlRight": 0xA3, "ShiftLeft": 0xA0, "ShiftRight": 0xA1,
    "AltLeft": 0xA4, "AltRight": 0xA5, "MetaLeft": 0x5B, "MetaRight": 0x5C,
    "Minus": 0xBD, "Equal": 0xBB, "BracketLeft": 0xDB, "BracketRight": 0xDD,
    "Backslash": 0xDC, "Semicolon": 0xBA, "Quote": 0xDE, "Comma": 0xBC,
    "Period": 0xBE, "Slash": 0xBF, "Backquote": 0xC0,
    "PrintScreen": 0x2C, "ScrollLock": 0x91, "Pause": 0x13, "NumLock": 0x90,
    "Numpad0": 0x60, "Numpad1": 0x61, "Numpad2": 0x62, "Numpad3": 0x63, "Numpad4": 0x64,
    "Numpad5": 0x65, "Numpad6": 0x66, "Numpad7": 0x67, "Numpad8": 0x68, "Numpad9": 0x69,
    "NumpadAdd": 0x6B, "NumpadSubtract": 0x6D, "NumpadMultiply": 0x6A,
    "NumpadDivide": 0x6F, "NumpadDecimal": 0x6E, "NumpadEnter": 0x0D,
}

_EXTENDED = {
    "ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown", "Insert", "Delete", "Home",
    "End", "PageUp", "PageDown", "ControlRight", "AltRight", "NumLock", "PrintScreen",
    "NumpadEnter", "NumpadDivide",
}


def key_vk(vk: int, down: bool, extended: bool = False) -> bool:
    return _key(vk, down, extended)


def key_code(code: str, down: bool) -> bool:
    vk = _KEYMAP.get(code)
    if vk is None:
        return False
    return _key(vk, down, code in _EXTENDED)


class InputState:
    """Tracks pressed keys/buttons so they can be released on disconnect."""

    def __init__(self) -> None:
        self._keys: dict[int, bool] = {}
        self._buttons: set[str] = set()

    def key_code(self, code: str, down: bool) -> bool:
        ok = key_code(code, down)
        vk = _KEYMAP.get(code)
        if vk is not None and ok:
            if down:
                self._keys[vk] = code in _EXTENDED
            else:
                self._keys.pop(vk, None)
        return ok

    def button(self, name: str, down: bool) -> bool:
        ok = button(name, down)
        if ok:
            if down:
                self._buttons.add(name)
            else:
                self._buttons.discard(name)
        return ok

    def release_all(self) -> None:
        for vk, ext in list(self._keys.items()):
            _key(vk, False, ext)
        self._keys.clear()
        for name in list(self._buttons):
            button(name, False)
        self._buttons.clear()

    def dry_log(self) -> list[str]:
        return _DRY_LOG[-20:]
