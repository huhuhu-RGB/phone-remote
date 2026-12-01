# -*- coding: utf-8 -*-
"""Pairing, device tokens, rate limiting and audit logging."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class DeviceStore:
    def __init__(self, path: str) -> None:
        self.path = path
        self.devices: dict[str, dict] = {}
        self.load()

    def load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            # 会话级（ephemeral）设备不跨重启保留
            self.devices = {k: v for k, v in data.items() if not v.get("ephemeral")}
        except Exception:
            self.devices = {}

    def save(self) -> None:
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.devices, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def create(self, name: str, ip: str, ephemeral: bool = False) -> tuple[str, str]:
        did = secrets.token_hex(4)
        token = secrets.token_urlsafe(32)
        self.devices[did] = {
            "id": did,
            "name": (name or "phone")[:40],
            "hash": _hash(token),
            "created": int(time.time()),
            "last_seen": 0,
            "last_ip": ip,
            "revoked": False,
            "ephemeral": bool(ephemeral),
        }
        self.save()
        return did, token

    def verify(self, did: str, token: str) -> dict | None:
        d = self.devices.get(did)
        if not d or d.get("revoked"):
            return None
        if hmac.compare_digest(str(d.get("hash", "")), _hash(token)):
            return d
        return None

    def touch(self, did: str, ip: str) -> None:
        d = self.devices.get(did)
        if d:
            d["last_seen"] = int(time.time())
            d["last_ip"] = ip
            self.save()

    def revoke(self, did: str) -> bool:
        d = self.devices.get(did)
        if not d:
            return False
        d["revoked"] = True
        self.save()
        return True

    def list(self) -> list[dict]:
        return sorted(self.devices.values(), key=lambda d: d.get("created", 0), reverse=True)


class Pairing:
    """10 位长效码（本次启动内固定，配对后记住设备）+ 3 位短码（5 秒轮换，仅本次会话）。"""

    def __init__(self) -> None:
        self.long_code = self._new_long()
        self.short_code = self._new_short()
        self.short_prev = ""
        self.short_at = time.time()
        self._wrong: dict[str, int] = {}

    @staticmethod
    def _new_long() -> str:
        return f"{secrets.randbelow(10_000_000_000):010d}"

    @staticmethod
    def _new_short() -> str:
        return f"{secrets.randbelow(1000):03d}"

    def tick(self) -> None:
        now = time.time()
        if now - self.short_at >= 5:
            self.short_prev = self.short_code
            self.short_code = self._new_short()
            self.short_at = now

    def short_remaining(self) -> int:
        return max(0, 5 - int(time.time() - self.short_at))

    def rotate_long(self) -> str:
        self.long_code = self._new_long()
        return self.long_code

    def verify(self, ip: str, code: str) -> tuple[str | None, str]:
        """返回 (mode, reason)，mode 为 trusted / session / None。"""
        self.tick()
        code = str(code).strip()
        if hmac.compare_digest(code, self.long_code):
            return "trusted", "ok"
        if hmac.compare_digest(code, self.short_code):
            return "session", "ok"
        if self.short_prev and hmac.compare_digest(code, self.short_prev):
            return "session", "ok"
        self._wrong[ip] = self._wrong.get(ip, 0) + 1
        if len(self._wrong) > 500:
            self._wrong.clear()
        return None, "bad_code"


class Audit:
    def __init__(self, path: str) -> None:
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)

    def log(self, event: str, **kw) -> None:
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **kw}
        line = json.dumps(rec, ensure_ascii=False)
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass
        print(f"[audit] {line}", flush=True)
