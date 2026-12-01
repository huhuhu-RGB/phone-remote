[![下载](https://img.shields.io/github/v/release/huhuhu-RGB/phone-remote?label=%E4%B8%8B%E8%BD%BD)](https://github.com/huhuhu-RGB/phone-remote/releases/latest)

## 下载（普通用户看这里）

不想装 Python、不想编译？直接去 **[Releases](https://github.com/huhuhu-RGB/phone-remote/releases/latest)** 下载：

- **phone-remote.zip**：Windows 端（解压运行 `phone-remote.exe`）+ 安卓 `phone-remote.apk` + 使用说明

电脑需要 Windows 10/11，手机需要 Android 8.0 以上。
# phone-remote · 手机远控

用手机在局域网 / 校园网里远程控制自己的 Windows 电脑。电脑端是 Python 服务 + 网页前端，手机端是一个很小的 Android WebView 壳，不装 App 也能用浏览器直接连。

> **本项目的主要开发工作由 AI 助手 DeepSeek 4.1 Flash 完成。**
> 作者 [huhuhu-RGB](https://github.com/huhuhu-RGB) 只负责提出需求、试用和验收——说白了就是一个负责许愿的普通人。

---

## 功能

- **实时画面**：H.264（MSE）优先，设备不支持时自动回退 JPEG；顶栏实时显示分辨率、帧率、码率、丢包、RTT
- **操作**：单指拖动 = 鼠标、轻点 = 左键、长按 = 右键、双指 = 滚轮；另有「直接触控」模式
- **按住拖动**：右侧「拖」键点一下 = 按住左键，再点松开，用于拖拽窗口/选中文本
- **键盘**：文字走 Unicode 注入，绕过电脑输入法直接输入中文；退格同步
- **自定义键位**：默认无键位，键位可放在屏幕任意位置，半透明；可调宽/高/圆角/圆形/触发范围；布局可保存、导出/导入 JSON
- **声音**：WASAPI loopback 抓系统声音，PCM 推流，手机 Web Audio 播放
- **配对**：
  - **10 位长效码**（本次运行固定）：输入后电脑记住这台手机，以后免配对
  - **3 位临时码**（每 5 秒轮换）：仅本次会话有效，下次需要重新配对
- **账户**：每台电脑一个独立账户（账户 ID + 电脑名），设备白名单、审计日志、随时撤销
- **跨网**：可配合 frp / ngrok / cloudflared 等隧穿工具使用（启动加 `--allow-any`）

## 架构

```
手机浏览器 / Android WebView
   │  HTTPS/WSS（局域网内为 HTTP/WS）
   ▼
PC 端 Python（aiohttp）
   ├─ 鉴权：配对码 / 设备令牌 / IP 白名单 / 审计
   ├─ 采集：dxcam（DXGI）→ H.264（ffmpeg）或 JPEG（simplejpeg）
   ├─ 输入：SendInput（绝对/相对移动、按键、Unicode 文本）
   └─ 声音：WASAPI loopback → PCM
```

## 快速开始（源码运行）

### 电脑端

需要 Python 3.10+（推荐 3.12）和 ffmpeg（`imageio-ffmpeg` 会自动带一个）。

```bash
pip install -r requirements.txt
python server.py
```

如果电脑在校园网等非私有网段，设置一下额外允许的 CIDR：

```bash
set PHONE_REMOTE_EXTRA_CIDR=114.213.64.0/19   # Windows
export PHONE_REMOTE_EXTRA_CIDR=114.213.64.0/19 # Linux/macOS
```

启动后控制台会打印账户、长效码、临时码和访问地址；也可以打开 <http://127.0.0.1:18080/admin> 查看二维码和设备列表。

### 手机端

1. 手机和电脑连同一个局域网
2. 浏览器打开 `http://电脑IP:18080/`（端口 **18080**）
3. 输入 10 位长效码（以后免配对）或 3 位临时码（仅本次）

### 打包 Windows EXE

```bash
pip install pyinstaller
pyinstaller --noconfirm --onedir --name phone-remote ^
  --add-data "web;web" ^
  --collect-all imageio_ffmpeg --collect-all soundcard --collect-all comtypes --collect-all dxcam ^
  --hidden-import=simplejpeg --hidden-import=mss launcher.py
```

产物在 `dist/phone-remote/`。

> 注意：请把程序解压到桌面或文档等普通目录运行。某些受管控的目录会给文件打上「低完整性」标签，导致 `SendInput` 被系统静默丢弃（表现为手机能看画面但电脑鼠标不动）。

### 打包 Android APK

需要 JDK 17 + Android SDK（build-tools 34 / platform 35）。

把 SDK 放到 `tools/android/sdk`、JDK 放到 `tools/android/jdk`，或设置环境变量 `ANDROID_SDK` / `JAVA_HOME`，然后：

```bat
cd android
build_apk.bat
```

产物 `android/phone-remote.apk`。签名用的 keystore 会生成在 `android/phone-remote.jks`，**不要提交到仓库**。

## 配对与安全

- 10 位长效码每次启动重新生成，换机器就是另一个账户
- 3 位临时码每 5 秒轮换，只用于临时连一次
- 配对接口有每 IP 每分钟 30 次的限速
- 默认只接受内网来源（10/8、172.16/12、192.168/16、127/8 以及本校园网段）
- 跨网隧穿时需要 `--allow-any`，此时请只用 10 位长效码，用完关闭隧道
- 目前传输是 **HTTP 明文**（局域网内），公网请务必配合隧穿工具的 HTTPS
- 仅用于控制自己拥有或获授权的设备；连接前请取得对方同意

## 已知限制

- UAC 安全桌面和锁屏界面无法控制（系统设计）
- 手机热点 / 移动网络通常封禁入站，不能直接当公网服务器
- 跨网直连需要公网 IP + 入站放行，多数校园网不满足
- 目前仅支持单显示器、Windows 被控端

## 目录

```
server.py        HTTP + WebSocket 主服务
auth.py          配对码、设备令牌、审计
capture.py       截屏（dxcam / mss）与 JPEG 编码
h264.py          ffmpeg H.264 推流
audio.py         WASAPI loopback 采集
input_win.py     SendInput 输入注入
launcher.py      EXE 入口（启动服务并打开控制台）
web/             手机端页面
android/         Android WebView 壳
```

## 许可证

MIT，见 [LICENSE](LICENSE)。第三方组件许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
