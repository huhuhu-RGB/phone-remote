# -*- coding: utf-8 -*-
"""H.264 live stream: ffmpeg captures the desktop (gdigrab) and emits MPEG-TS for MSE."""
from __future__ import annotations

import queue
import subprocess
import threading

try:
    import imageio_ffmpeg

    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # pragma: no cover
    FFMPEG = None

CREATE_NO_WINDOW = 0x08000000


class H264Stream:
    def __init__(self, width: int = 1600, height: int = 900, fps: int = 30, bitrate: str = "6M") -> None:
        if not FFMPEG:
            raise RuntimeError("ffmpeg not available")
        cmd = [
            FFMPEG, "-hide_banner", "-loglevel", "error",
            "-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", "0", "-i", "desktop",
            "-vf", f"scale={width}:{height}",
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
            "-profile:v", "baseline", "-level", "4.0", "-pix_fmt", "yuv420p",
            "-b:v", bitrate, "-maxrate", "8M", "-bufsize", "2M",
            "-g", "15", "-sc_threshold", "0",
            "-f", "mp4", "-movflags", "+frag_keyframe+empty_moov+default_base_moof",
            "-frag_duration", "100000",
            "-flush_packets", "1", "pipe:1",
        ]
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            creationflags=CREATE_NO_WINDOW,
        )
        self.q: "queue.Queue[bytes]" = queue.Queue(maxsize=64)
        self._stop = False
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self) -> None:
        assert self.proc.stdout is not None
        while not self._stop:
            data = self.proc.stdout.read(4096)
            if not data:
                break
            try:
                self.q.put(data, timeout=0.5)
            except queue.Full:
                pass

    def read(self, timeout: float = 0.5):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop(self) -> None:
        self._stop = True
        try:
            self.proc.terminate()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=2)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
