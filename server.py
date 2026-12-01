# -*- coding: utf-8 -*-
"""phone-remote agent: HTTP + WebSocket screen streaming and input injection.

Run:  python server.py [--port 18080]
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import os
import secrets
import socket
import struct
import sys
import threading
import time
from pathlib import Path

from aiohttp import WSMsgType, web

import auth
import audio
import capture
import h264
import input_win

FROZEN = getattr(sys, "frozen", False)
BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
WEB = BASE / "web"
DATA = (Path(sys.executable).resolve().parent / "data") if FROZEN else (Path(__file__).resolve().parent / "data")
DATA.mkdir(parents=True, exist_ok=True)

DEVICES_PATH = str(DATA / "devices.json")
AUDIT_PATH = str(DATA / "audit.jsonl")
SESSION_PATH = DATA / "session.json"
ACCOUNT_PATH = DATA / "account.json"


def _load_account() -> dict:
    try:
        return json.loads(ACCOUNT_PATH.read_text(encoding="utf-8"))
    except Exception:
        acct = {"id": secrets.token_hex(4), "name": socket.gethostname()}
        try:
            ACCOUNT_PATH.write_text(json.dumps(acct, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        return acct


ACCOUNT = _load_account()

# 只接受内网来源，避免把服务暴露给公网扫描
ALLOW_NETS = [
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")
]
# 需要额外的网段（如校园网）时，用逗号分隔设置 PHONE_REMOTE_EXTRA_CIDR
_extra_cidr = os.environ.get("PHONE_REMOTE_EXTRA_CIDR", "")
if _extra_cidr.strip():
    ALLOW_NETS += [ipaddress.ip_network(x.strip()) for x in _extra_cidr.split(",") if x.strip()]

STORE = auth.DeviceStore(DEVICES_PATH)
PAIRING = auth.Pairing()
AUDIT = auth.Audit(AUDIT_PATH)

CAPTURER = capture.Capturer()
CAP_LOCK = threading.Lock()

FRAME_HEADER = struct.Struct("<cBHHHHHI")  # magic, ver, w, h, cx, cy, flags, seq
PORT = 18080
H264_BUSY = False
ALLOW_ANY = False  # 隧穿/公网访问时置 True，跳过内网来源限制


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def ip_allowed(ip: str | None) -> bool:
    if ALLOW_ANY:
        return True
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(str(ip).split("%")[0])
    except ValueError:
        return False
    return any(addr in net for net in ALLOW_NETS)


def global_ipv6() -> str:
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET6):
            addr = info[4][0].split("%")[0]
            try:
                if ipaddress.ip_address(addr).is_global:
                    return addr
            except ValueError:
                pass
    except Exception:
        pass
    return ""


def write_session() -> None:
    data = {
        "url": f"http://{lan_ip()}:{PORT}/",
        "long_code": PAIRING.long_code,
        "short_code": PAIRING.short_code,
        "port": PORT,
        "started": int(time.time()),
        "account": ACCOUNT,
    }
    v6 = global_ipv6()
    if v6:
        data["url6"] = f"http://[{v6}]:{PORT}/"
    SESSION_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


@web.middleware
async def guard(request: web.Request, handler):
    if not ALLOW_ANY and not ip_allowed(request.remote):
        AUDIT.log("deny_ip", ip=request.remote, path=request.path)
        return web.Response(status=403, text="forbidden")
    resp = await handler(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("Cache-Control", "no-store, max-age=0")
    resp.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' blob: data:; media-src 'self' blob:; connect-src 'self' ws: wss:; "
        "base-uri 'none'; frame-ancestors 'none'",
    )
    return resp


class Session:
    def __init__(self, ws: web.WebSocketResponse, device: dict, ip: str, codec: str = "jpeg") -> None:
        self.ws = ws
        self.device = device
        self.ip = ip
        self.codec = codec
        self._h264 = None
        self._audio = None
        self._audio_task = None
        self.cfg = {"width": 1280, "quality": 52, "fps": 20, "auto": True}
        self.input = input_win.InputState()
        self.seq = 0
        self.frames = 0
        self.bytes_sent = 0
        self.started = time.time()
        self._stop = False
        self._last_jpeg = b""
        self._last_cursor = None

    # ---------- rendering ----------
    def _render(self):
        with CAP_LOCK:
            frame = CAPTURER.grab_bgr()
        if frame is None:
            return None
        data, (w, h) = capture.encode_bgr(frame, self.cfg["width"], self.cfg["quality"])
        px, py = capture.cursor_pos()
        fh, fw = frame.shape[:2]
        cx = int(px * w / max(1, fw))
        cy = int(py * h / max(1, fh))
        flags = 0
        if 0 <= cx < w and 0 <= cy < h:
            flags |= 1
        else:
            cx = max(0, min(w - 1, cx))
            cy = max(0, min(h - 1, cy))
        cursor = (cx, cy, flags)
        frame_changed = data != self._last_jpeg
        if not self.cfg.get("dedup", True):
            frame_changed = True
        cursor_changed = cursor != self._last_cursor
        if not frame_changed and not cursor_changed:
            return None
        self._last_cursor = cursor
        if not frame_changed:
            return ("cursor", cx, cy, flags, w, h)
        self._last_jpeg = data
        return ("frame", data, w, h, cx, cy, flags)

    async def stream(self) -> None:
        loop = asyncio.get_running_loop()
        while not self.ws.closed and not self._stop:
            t0 = loop.time()
            try:
                res = await loop.run_in_executor(None, self._render)
            except Exception as exc:  # pragma: no cover
                print(f"[stream] render error: {exc}", flush=True)
                await asyncio.sleep(0.3)
                continue
            if res is None:
                await asyncio.sleep(1.0 / max(1, int(self.cfg["fps"])))
                continue
            try:
                if res[0] == "frame":
                    _, data, w, h, cx, cy, flags = res
                    header = FRAME_HEADER.pack(b"F", 1, w, h, cx, cy, flags, self.seq & 0xFFFFFFFF)
                    self.seq += 1
                    await self.ws.send_bytes(header + data)
                    self.frames += 1
                    self.bytes_sent += len(data)
                else:
                    _, cx, cy, flags, w, h = res
                    await self.ws.send_json({"t": "cursor", "x": cx, "y": cy, "f": flags, "w": w, "h": h})
            except Exception:
                break
            dt = loop.time() - t0
            target = 1.0 / max(1, int(self.cfg["fps"]))
            if self.cfg.get("auto", True):
                if dt > target * 2.2 and self.cfg["quality"] > 28:
                    self.cfg["quality"] -= 4
                elif dt < target * 0.75 and self.cfg["quality"] < 72:
                    self.cfg["quality"] += 1
            if dt < target:
                await asyncio.sleep(target - dt)

    # ---------- input ----------
    async def receive(self) -> None:
        async for msg in self.ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    obj = json.loads(msg.data)
                except Exception:
                    continue
                try:
                    await self.on_msg(obj)
                except Exception as exc:  # pragma: no cover
                    print(f"[input] error: {exc}", flush=True)
            elif msg.type == WSMsgType.ERROR:
                break

    async def on_msg(self, obj: dict) -> None:
        t = obj.get("t")
        if t == "cfg":
            if "width" in obj:
                self.cfg["width"] = max(480, min(2560, int(obj["width"])))
            if "quality" in obj:
                self.cfg["quality"] = max(10, min(90, int(obj["quality"])))
                self.cfg["auto"] = False
            if "fps" in obj:
                self.cfg["fps"] = max(1, min(60, int(obj["fps"])))
            if "auto" in obj:
                self.cfg["auto"] = bool(obj["auto"])
            if "dedup" in obj:
                self.cfg["dedup"] = bool(obj["dedup"])
        elif t == "k":
            self.input.key_code(str(obj.get("c", "")), bool(obj.get("a")))
        elif t == "text":
            input_win.text(str(obj.get("s", ""))[:4000])
        elif t == "mm":
            input_win.move_abs(obj.get("x", 0.0), obj.get("y", 0.0))
        elif t == "mr":
            input_win.move_rel(obj.get("dx", 0), obj.get("dy", 0))
        elif t == "mb":
            self.input.button(str(obj.get("b", "left")), bool(obj.get("a")))
        elif t == "wheel":
            input_win.wheel(int(obj.get("dy", 0)), bool(obj.get("h", False)))
        elif t == "audio":
            await self.set_audio(bool(obj.get("on")))
        elif t == "release":
            self.input.release_all()
        elif t == "ping":
            await self.ws.send_json({"t": "pong", "id": obj.get("id")})

    async def stream_h264(self) -> None:
        loop = asyncio.get_running_loop()
        while not self.ws.closed and not self._stop and self._h264 is not None:
            data = await loop.run_in_executor(None, self._h264.read)
            if data is None:
                continue
            try:
                await self.ws.send_bytes(b"V" + data)
            except Exception:
                break
            self.bytes_sent += len(data)

    async def audio_loop(self) -> None:
        loop = asyncio.get_running_loop()
        while not self.ws.closed and self._audio is not None:
            data = await loop.run_in_executor(None, self._audio.read)
            if data is None:
                continue
            try:
                await self.ws.send_bytes(b"A" + data)
            except Exception:
                break

    async def set_audio(self, on: bool) -> None:
        if on and self._audio is None:
            try:
                self._audio = audio.AudioStream()
            except Exception as exc:
                await self.ws.send_json({"t": "audio", "on": False, "error": str(exc)})
                return
            self._audio_task = asyncio.create_task(self.audio_loop())
            await self.ws.send_json({"t": "audio", "on": True, "sr": self._audio.sr})
        elif not on and self._audio is not None:
            self.stop_audio()
            await self.ws.send_json({"t": "audio", "on": False})

    def stop_audio(self) -> None:
        if self._audio_task is not None:
            self._audio_task.cancel()
            self._audio_task = None
        if self._audio is not None:
            try:
                self._audio.stop()
            except Exception:
                pass
            self._audio = None

    async def cursor_loop(self) -> None:
        sw, sh = capture.primary_size()
        while not self.ws.closed and not self._stop:
            try:
                x, y = capture.cursor_pos()
                await self.ws.send_json({"t": "cursor", "nx": x / max(1, sw), "ny": y / max(1, sh)})
            except Exception:
                break
            await asyncio.sleep(1 / 15)

    async def run(self) -> None:
        global H264_BUSY
        await self.ws.send_json({
            "t": "hello",
            "device": self.device.get("name", ""),
            "screen": input_win.screen_metrics(),
            "cfg": self.cfg,
            "codec": self.codec,
            "server": "phone-remote/0.2",
        })

        tasks = []
        if self.codec == "h264" and h264.FFMPEG:
            for _ in range(20):  # 等上一个会话释放编码器
                if not H264_BUSY:
                    break
                await asyncio.sleep(0.1)
        if self.codec == "h264" and h264.FFMPEG and not H264_BUSY:
            H264_BUSY = True
            try:
                self._h264 = h264.H264Stream()
                await self.ws.send_json({"t": "h264", "w": 1600, "h": 900})
                tasks = [
                    asyncio.create_task(self.stream_h264()),
                    asyncio.create_task(self.receive()),
                    asyncio.create_task(self.cursor_loop()),
                ]
            except Exception as exc:
                print(f"[h264] start failed: {exc}", flush=True)
                self._h264 = None
                H264_BUSY = False
        if not tasks:
            self.codec = "jpeg"
            tasks = [asyncio.create_task(self.stream()), asyncio.create_task(self.receive())]

        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        self._stop = True
        for p in pending:
            p.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        if self._h264 is not None:
            self._h264.stop()
            self._h264 = None
            H264_BUSY = False
        self.stop_audio()
        self.input.release_all()
        dur = time.time() - self.started
        kbps = (self.bytes_sent * 8 / 1000 / dur) if dur > 0 else 0
        AUDIT.log("disconnect", device=self.device.get("id"), ip=self.ip,
                  seconds=round(dur, 1), frames=self.frames, avg_kbps=round(kbps, 1), codec=self.codec)


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=15, max_msg_size=2 * 1024 * 1024)
    await ws.prepare(request)

    try:
        first = await asyncio.wait_for(ws.receive(), timeout=10)
    except asyncio.TimeoutError:
        await ws.close(code=4001, message=b"auth timeout")
        return ws

    if first.type != WSMsgType.TEXT:
        await ws.close(code=4001, message=b"auth required")
        return ws
    try:
        msg = json.loads(first.data)
    except Exception:
        await ws.close(code=4001, message=b"bad auth")
        return ws
    if msg.get("t") != "auth":
        await ws.close(code=4001, message=b"auth required")
        return ws

    did = str(msg.get("d") or request.query.get("d") or "")
    token = str(msg.get("token") or "")
    device = STORE.verify(did, token)
    if not device:
        AUDIT.log("auth_fail", device=did, ip=request.remote)
        await ws.close(code=4003, message=b"invalid token")
        return ws

    STORE.touch(did, request.remote or "?")
    AUDIT.log("connect", device=did, name=device.get("name"), ip=request.remote)
    print(f"[ws] {device.get('name')} ({did}) from {request.remote} connected", flush=True)

    session = Session(ws, device, request.remote or "?", (request.query.get("codec") or "jpeg").lower())
    await session.run()

    if not ws.closed:
        await ws.close()
    print(f"[ws] {did} closed after {time.time() - session.started:.1f}s, {session.frames} frames", flush=True)
    return ws


# ---------- HTTP ----------
async def index(request: web.Request) -> web.FileResponse:
    AUDIT.log("page", ip=request.remote,
              ua=(request.headers.get("User-Agent") or "")[:70],
              path=request.path_qs[:80])
    return web.FileResponse(WEB / "index.html")


async def favicon(request: web.Request) -> web.Response:
    return web.Response(status=204)


async def qr_png(request: web.Request) -> web.Response:
    try:
        import io

        import segno
    except Exception:
        return web.Response(status=404)
    url = f"http://{lan_ip()}:{PORT}/#c={PAIRING.long_code}"
    qr = segno.make(url, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=6, border=2)
    return web.Response(body=buf.getvalue(), content_type="image/png",
                        headers={"Cache-Control": "no-store"})


async def api_status(request: web.Request) -> web.Response:
    return web.json_response({
        "ok": True,
        "devices": len([d for d in STORE.list() if not d.get("revoked")]),
        "port": PORT,
        "account": ACCOUNT.get("id", ""),
    })


PAIR_ATTEMPTS: dict[str, list[float]] = {}


def pair_rate_ok(ip: str) -> bool:
    """每个 IP 每分钟最多 30 次配对尝试，防止短码被爆破。"""
    now = time.time()
    arr = [t for t in PAIR_ATTEMPTS.get(ip, []) if now - t < 60]
    PAIR_ATTEMPTS[ip] = arr
    if len(arr) >= 30:
        return False
    arr.append(now)
    if len(PAIR_ATTEMPTS) > 2000:
        PAIR_ATTEMPTS.clear()
    return True


async def api_pair(request: web.Request) -> web.Response:
    if not pair_rate_ok(request.remote or "?"):
        AUDIT.log("pair_rate_limited", ip=request.remote)
        return web.json_response({"ok": False, "error": "rate_limited"}, status=429)
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "bad_json"}, status=400)
    code = str(body.get("code", ""))
    name = str(body.get("name", ""))[:40]
    mode, reason = PAIRING.verify(request.remote or "?", code)
    if not mode:
        AUDIT.log("pair_fail", ip=request.remote, reason=reason)
        return web.json_response({"ok": False, "error": reason}, status=403)
    did, token = STORE.create(name or "phone", request.remote or "?", ephemeral=(mode == "session"))
    AUDIT.log("pair_ok", device=did, name=name, ip=request.remote, mode=mode)
    print(f"[pair] {name!r} from {request.remote} -> {did} ({mode})", flush=True)
    return web.json_response({"ok": True, "id": did, "token": token, "mode": mode})


async def admin(request: web.Request) -> web.Response:
    if request.remote not in ("127.0.0.1", "::1"):
        return web.Response(status=403, text="localhost only")
    rows = []
    for d in STORE.list():
        state = "已撤销" if d.get("revoked") else "有效"
        rows.append(
            f"<tr><td>{d.get('name')}</td><td><code>{d.get('id')}</code></td>"
            f"<td>{d.get('last_ip')}</td><td>{state}</td>"
            f"<td><form method=post action=/admin/revoke>"
            f"<input type=hidden name=id value={d.get('id')}><button>撤销</button></form></td></tr>"
        )
    html = f"""<!doctype html><meta charset=utf-8><title>设备管理</title>
<style>body{{font:14px system-ui;background:#111;color:#ddd;padding:24px}}
table{{border-collapse:collapse}}td,th{{border:1px solid #333;padding:6px 10px}}
button{{background:#333;color:#eee;border:1px solid #555;border-radius:6px;padding:4px 10px}}
.code{{font:30px ui-monospace,monospace;letter-spacing:8px;color:#4ade80}}</style>
<h2>已配对设备</h2>
<p>手机访问：<code>http://{lan_ip()}:{PORT}/</code></p>
<p style="display:flex;gap:18px;align-items:center;flex-wrap:wrap">
  <img id="qr" src="/qr.png" width="180" height="180" alt="配对二维码"
       style="background:#fff;padding:8px;border-radius:8px">
  <span>账户：<b>{ACCOUNT.get('name', '')}</b> <code>{ACCOUNT.get('id', '')}</code><br>
  长效配对码（10 位，配对后记住手机）：<span class="code" id="plong">{PAIRING.long_code}</span><br>
  临时配对码（3 位，5 秒轮换，仅本次会话）：<span class="code" id="pshort">{PAIRING.short_code}</span>
  （<span id="prem">{PAIRING.short_remaining()}</span> 秒后轮换）
  <form method=post action=/admin/rotate style="display:inline"><button>换长效码</button></form></span>
</p>
<table><tr><th>名称</th><th>ID</th><th>最近 IP</th><th>状态</th><th></th></tr>{''.join(rows)}</table>
<script src="/admin.js"></script>"""
    return web.Response(text=html, content_type="text/html")


async def admin_js(request: web.Request) -> web.Response:
    if request.remote not in ("127.0.0.1", "::1"):
        return web.Response(status=403, text="localhost only")
    js = (
        "let last='';"
        "setInterval(async()=>{try{"
        "const r=await fetch('/admin/code');const j=await r.json();"
        "document.getElementById('plong').textContent=j.long;"
        "document.getElementById('pshort').textContent=j.short;"
        "document.getElementById('prem').textContent=j.remaining;"
        "if(last&&last!==j.long){const q=document.querySelector('#qr');if(q)q.src='/qr.png?t='+Date.now();}"
        "last=j.long;"
        "}catch(e){}},1000);"
    )
    return web.Response(text=js, content_type="application/javascript")


async def admin_code(request: web.Request) -> web.Response:
    if request.remote not in ("127.0.0.1", "::1"):
        return web.Response(status=403, text="localhost only")
    return web.json_response({
        "long": PAIRING.long_code,
        "short": PAIRING.short_code,
        "remaining": PAIRING.short_remaining(),
    })


async def admin_rotate(request: web.Request) -> web.Response:
    if request.remote not in ("127.0.0.1", "::1"):
        return web.Response(status=403, text="localhost only")
    code = PAIRING.rotate_long()
    write_session()
    AUDIT.log("pair_long_rotated", code=code)
    print(f"[pair] 长效配对码已刷新: {code}", flush=True)
    raise web.HTTPFound("/admin")


async def admin_revoke(request: web.Request) -> web.Response:
    if request.remote not in ("127.0.0.1", "::1"):
        return web.Response(status=403, text="localhost only")
    data = await request.post()
    did = str(data.get("id", ""))
    STORE.revoke(did)
    AUDIT.log("revoke", device=did)
    raise web.HTTPFound("/admin")


async def _serve(runner: web.AppRunner, host: str) -> None:
    await runner.setup()
    targets = ["0.0.0.0", "::"] if host in ("0.0.0.0", "::") else [host]
    started = []
    for h in targets:
        try:
            site = web.TCPSite(runner, h, PORT)
            await site.start()
            started.append(h)
        except OSError as exc:
            print(f"[bind] {h}:{PORT} failed: {exc}", flush=True)
    print(f"[listen] {', '.join(started) or 'none'}:{PORT}", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


def main() -> None:
    global PORT, ALLOW_ANY
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "18080")))
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--allow-any", action="store_true",
                    help="允许任意来源（配合 frp/ngrok/cloudflared 等隧穿时使用）")
    args = ap.parse_args()
    PORT = args.port
    ALLOW_ANY = bool(args.allow_any) or os.environ.get("PHONE_REMOTE_ALLOW_ANY") == "1"

    app = web.Application(middlewares=[guard])
    app.router.add_get("/", index)
    app.router.add_get("/favicon.ico", favicon)
    app.router.add_get("/qr.png", qr_png)
    app.router.add_get("/api/status", api_status)
    app.router.add_post("/api/pair", api_pair)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/admin", admin)
    app.router.add_get("/admin/code", admin_code)
    app.router.add_get("/admin.js", admin_js)
    app.router.add_post("/admin/rotate", admin_rotate)
    app.router.add_post("/admin/revoke", admin_revoke)
    app.router.add_static("/static/", WEB, show_index=False)

    write_session()
    url = f"http://{lan_ip()}:{PORT}/"
    print("=" * 66, flush=True)
    print(f"phone-remote 已启动 · {url}", flush=True)
    print(f"账户: {ACCOUNT.get('name', '')} ({ACCOUNT.get('id', '')})", flush=True)
    print(f"长效配对码: {PAIRING.long_code}   （10 位，配对后记住手机）", flush=True)
    print(f"临时配对码: {PAIRING.short_code}   （3 位，5 秒轮换，仅本次会话）", flush=True)
    v6 = global_ipv6()
    if v6:
        print(f"公网 IPv6: http://[{v6}]:{PORT}/", flush=True)
    print(f"抓屏后端: {CAPTURER.backend}   输入注入: {'DRY-RUN' if input_win.DRY else 'SendInput'}", flush=True)
    if ALLOW_ANY:
        print("⚠ 隧穿模式：已允许任意来源，请勿在无配对码的情况下长期暴露公网", flush=True)
    try:
        import segno
        qr = segno.make(f"{url}#c={PAIRING.long_code}", error="m")
        qr.terminal(compact=True)
    except Exception:
        pass
    print("=" * 66, flush=True)

    runner = web.AppRunner(app, access_log=None)
    asyncio.run(_serve(runner, args.host))


if __name__ == "__main__":
    main()
