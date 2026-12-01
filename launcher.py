# -*- coding: utf-8 -*-
"""Desktop entry point: start the agent and open the pairing console."""
from __future__ import annotations

import ctypes
import sys
import threading
import time
import webbrowser

try:  # Windows 控制台默认 GBK，切成 UTF-8 才能正常显示中文和二维码
    ctypes.windll.kernel32.SetConsoleOutputCP(65001)
    ctypes.windll.kernel32.SetConsoleCP(65001)
except Exception:
    pass
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import server


def open_console() -> None:
    time.sleep(1.5)
    try:
        webbrowser.open(f"http://127.0.0.1:{server.PORT}/admin")
    except Exception:
        pass


def check_integrity() -> None:
    """低完整性目录会导致 SendInput 被 UIPI 丢弃，提前提示。"""
    try:
        import ctypes
        from ctypes import wintypes

        adv = ctypes.windll.advapi32
        k32 = ctypes.windll.kernel32
        token = wintypes.HANDLE()
        if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
            return
        size = wintypes.DWORD(0)
        adv.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        adv.GetTokenInformation(token, 25, buf, size.value, ctypes.byref(size))
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        s = ctypes.c_wchar_p()
        adv.ConvertSidToStringSidW(sid, ctypes.byref(s))
        k32.CloseHandle(token)
        if s.value and s.value.endswith("-4096"):
            print("=" * 66, flush=True)
            print("⚠ 当前目录带低完整性标签，鼠标/键盘注入会被系统丢弃。", flush=True)
            print("  请把整个文件夹解压到桌面或文档再运行。", flush=True)
            print("=" * 66, flush=True)
    except Exception:
        pass


def main() -> None:
    check_integrity()
    threading.Thread(target=open_console, daemon=True).start()
    server.main()


if __name__ == "__main__":
    main()
