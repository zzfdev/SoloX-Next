# SoloX-Next

[English](README.md) · [上游 v2.9.3](https://github.com/smart-test-ti/SoloX/tree/v2.9.3) · [第三方许可](THIRD_PARTY_NOTICES.md)

SoloX-Next 是基于 SoloX 的**非官方增量源码项目**，用于在本机采集移动应用性能。
它新增 iOS 27 USB 采集，并修正 Android 帧率测量。请自备上游源码，在本地组装运行。
本项目没有发布 PyPI 包或预编译应用。

| 功能 | 改动 |
| --- | --- |
| Android FPS 与卡顿 | 按当前焦点 Activity 匹配渲染图层，支持 Android 16 风格的 SurfaceView/BLAST。用新增呈现帧数和实际耗时计算 FPS，丢弃失效窗口、过期和重叠请求。 |
| iOS 27 USB | 每个本地服务一次采集一台设备、一个前台应用。可看应用及系统 CPU、内存占用、整屏 FPS、整机 GPU 和进程网络流量；可另选低频采集整机电量、温度。 |
| 报告 | 区分实测零值和缺失值，支持实时图表、历史分析、iOS 27 离线 HTML 及 Excel（.xls）有效数据导出。 |

## 安装和启动

准备 Git 和 **CPython 3.12**。下列命令适用于 macOS/Linux 的 POSIX 终端。
Windows PowerShell 可用 `py -3.12 -m venv .venv` 建环境，再用
`.\.venv\Scripts\Activate.ps1` 激活；尚未验证 Windows 真机环境。

1. 单独下载[官方 v2.9.3 源码 tar.gz](https://github.com/smart-test-ti/SoloX/archive/refs/tags/v2.9.3.tar.gz)，
   放在本仓库之外。请使用 GitHub 源码归档，不能用 ZIP、PyPI 源码包或已修改的工作目录。
   原版网页会使用单独授权的 Highcharts/Highstock，启动前请确认你的使用场景符合
   [第三方许可](THIRD_PARTY_NOTICES.md)。
2. 在 **SoloX-Next 根目录**执行，替换归档路径：

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python assemble.py /path/to/SoloX-2.9.3.tar.gz
python -m pip install -r requirements-ios27.txt
python -m pip check
python run.py
```

仅测 Android 时将 `requirements-ios27.txt` 换为 `requirements.txt`。
另行安装 Android SDK Platform-Tools，让终端可以找到 `adb`。
录屏、投屏还需要自行安装 `scrcpy` 并加入 PATH。组装过程无需联网。
安装 Python 依赖一般需要网络，若有完整的本地 wheel 包目录，可用
`python -m pip install --no-index --find-links /path/to/wheels -r requirements-ios27.txt`。

3. 打开 [Android 页面](http://127.0.0.1:50003/?platform=Android&lan=cn)
   或 [iOS 页面](http://127.0.0.1:50003/?platform=iOS&lan=cn)。选择设备、应用和指标，
   点击开始，操作目标应用，再点击停止并查看报告。按 Ctrl+C 退出。
   端口占用时可用 `python run.py --port 5050`。启动器仅监听本机回环地址，
   请勿将开发服务器暴露到公网。

### 采集口径

- **Android：**开启 USB 调试并授权，保持目标应用在前台。默认勾选 SurfaceView，
  按 SurfaceFlinger 呈现时间采集；取消勾选则读取 HWUI 的 `gfxinfo` 帧统计。
  已确认图层有效但没有新帧时，FPS 可以为 0。焦点不匹配、图层不支持或环形记录
  断裂时显示缺失，不用屏幕刷新率推算应用帧率。
- **仅 iOS 27：**通过 USB 连接一台已配对、解锁的设备，开启开发者模式，
  使用兼容的 Xcode 准备个性化开发者镜像，手动打开目标应用。
  网页不会自动配对、挂载镜像或启动应用。此采集器不覆盖 iOS 17–26。
  FPS 和 GPU 是整机指标。网页网络流量在首个有效读数后计算差值，进程变化或
  计数器回退时重建基线。电量与温度独立采样，缺失时不补零。

可选命令行探针（五类性能指标，不含电池，先停止网页采集）：

```sh
cd runtime
python -m ios27_probe --help
python -m ios27_probe devices
python -m ios27_probe apps
python -m ios27_probe sample --bundle com.example.app --seconds 65
```

请替换示例包名。探针默认只检查镜像，明确添加 `--mount-ddi` 才允许下载及挂载缺失镜像。
网页报告位于 `runtime/report/`，探针输出位于 `runtime/reports-ios27/`；
这些文件可能包含设备标识和应用信息，请保存在本地。重新组装前将整个
`runtime/` 移到本仓库之外，脚本不会覆盖已有目录。

## 复现与验证

`assemble.py` 根据相对路径和内容的 SHA-256 摘要校验从官方归档选取的 79 个运行文件，
跳过 ADB 和 scrcpy 二进制目录，向 9 个文件应用[集成补丁](patches/integration.patch)，
校验结果，再复制[新增和替换的源码](overlay/)。只需上游归档、Python 和 Git 命令，
无需原仓库、提交历史或连接设备。修改 `overlay/` 后请重新组装。
直接执行 `pip install solox` 安装的是上游版本。

在根目录激活虚拟环境后运行：

```sh
python -m pip install -r requirements-test.txt
cd runtime
python -m pytest -q ../tests
```

可选网页测试（在 `runtime/` 下执行，需安装 Google Chrome）：

```sh
python -m pip install playwright==1.66.1
python -m pytest -q ../tests/android_fps_browser.py ../tests/ios27_browser.py
```

本版本在 macOS / Python 3.12 上通过 59 项离线测试和 2 项本地 Chrome 场景测试。
模拟数据覆盖帧记录解析、会话隔离、DVT 回放、缺失值和报告导出。
这些测试不代表真机兼容性或测量精度认证；尚需按目标设备核对 Instruments 量纲、
各厂商图层、长时网络计数和旧版设备表现。

## 许可

新增内容采用 **[GPL-3.0-or-later](LICENSE)**，SoloX 原有代码保留
**[MIT 全文](LICENSES/SoloX-MIT.txt)** 和版权：
Copyright (c) 2022 ~ now SoloX . Rafa Chen。
iOS 采集器直接调用另行安装的 GPL 依赖 pymobiledevice3 11.83.0。
本仓库不分发原版网页资源、设备二进制工具、组装产物和个人报告。
如需再分发，请先阅读[来源及第三方许可说明](THIRD_PARTY_NOTICES.md)。
