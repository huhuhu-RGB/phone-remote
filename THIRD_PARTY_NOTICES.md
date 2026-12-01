# 第三方组件与许可

本项目源码以 MIT 许可发布。运行时依赖以下第三方组件，它们各自保留原有许可。

| 组件 | 用途 | 许可 |
|---|---|---|
| Python | 运行时 | PSF License |
| aiohttp | HTTP / WebSocket 服务 | Apache-2.0 |
| Pillow | 图像处理 | HPND |
| numpy | 数组运算 | BSD-3-Clause |
| mss | 截屏（备用后端） | MIT |
| dxcam | DXGI 截屏 | MIT |
| simplejpeg | JPEG 编码 | MIT |
| imageio-ffmpeg | 自带 ffmpeg 二进制 | BSD-2-Clause（其内置 FFmpeg 为 LGPL/GPL，见下） |
| soundcard | WASAPI loopback 采集 | BSD-3-Clause |
| segno | 二维码生成 | BSD-3-Clause |
| PyInstaller | 打包 EXE | GPL-2.0 + Bootloader Exception |
| comtypes | COM 绑定（dxcam 依赖） | MIT |
| Android SDK | 编译 APK | Apache-2.0（不随仓库分发） |

## 关于 FFmpeg

`imageio-ffmpeg` 会在安装时下载一份 FFmpeg 可执行文件。部分构建包含 **libx264**，该组件以 **GPL** 发布。

- 只发布本仓库源码、由使用者自行安装依赖时，不涉及再分发 FFmpeg。
- 如果发布打包好的 EXE（内含 FFmpeg），请遵守对应 FFmpeg 构建的 LGPL/GPL 条款（提供许可证与相应源码获取方式）。
