# -*- coding: utf-8 -*-
"""System-audio capture via WASAPI loopback, delivered as 16-bit mono PCM."""
from __future__ import annotations

import queue
import threading

import numpy as np


class AudioStream:
    def __init__(self, samplerate: int = 24000, channels: int = 2, block_ms: int = 40) -> None:
        import soundcard as sc

        self.sr = samplerate
        self.block = max(128, int(samplerate * block_ms / 1000))
        speaker = sc.default_speaker()
        mic = sc.get_microphone(id=str(speaker.name), include_loopback=True)
        self._rec = mic.recorder(samplerate=samplerate, channels=channels, blocksize=self.block)
        self._rec.__enter__()
        self._q: "queue.Queue[bytes]" = queue.Queue(maxsize=40)
        self._stop = False
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while not self._stop:
            try:
                data = self._rec.record(numframes=self.block)
            except Exception:
                break
            if data is None or len(data) == 0:
                continue
            mono = data.mean(axis=1) if getattr(data, "ndim", 1) > 1 else data
            pcm = (np.clip(mono, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
            try:
                self._q.put(pcm, timeout=0.2)
            except queue.Full:
                pass

    def read(self, timeout: float = 0.3):
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop(self) -> None:
        self._stop = True
        try:
            self._rec.__exit__(None, None, None)
        except Exception:
            pass
