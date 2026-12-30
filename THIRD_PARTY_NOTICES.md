# SoloX-Next · Licenses and provenance / 许可与来源

## What is published / 发布范围

**SoloX-Next changes — GPL-3.0-or-later.** The original contributions to this
source overlay, integration patch, assembly tools, tests and documentation are
licensed under the GNU General Public License, version 3 or (at your option)
any later version. See [LICENSE](LICENSE) for the full terms. This software
comes without warranty. The license does not replace upstream notices or
grant rights to third-party assets. No official affiliation is implied.

**SoloX v2.9.3 — MIT.** [smart-test-ti/SoloX](https://github.com/smart-test-ti/SoloX/tree/v2.9.3),
commit `0c8970f285abc5d0ebe993eb0b3ac51995685d2b`, source tree
`b6b0a6b7836b79d9855d02cb4d3cab15cb1ac89d`.
`Copyright (c) 2022 ~ now SoloX . Rafa Chen`.
The patch contains MIT-licensed SoloX source excerpts. Keep the unmodified
[upstream copyright, permission and warranty notice](LICENSES/SoloX-MIT.txt)
with copies or substantial portions of that code. This repository contains
changes relative to that version, not its history or a copy of its full tree.

**Modification notice, 2026-12-30.** `patches/integration.patch` changes
the upstream APM and PK collectors, reporting, API routes, web templates,
external tool lookup and update check. `overlay/solox/public/android_fps.py`
replaces the legacy sampler. The other overlay files add iOS 27 USB sampling,
battery telemetry, a CLI probe and browser integration. `assemble.py`,
`run.py` and `tests/` support this source distribution. The upstream version
in the locally assembled Python module identifies the baseline only.

本仓库新增内容采用 GPL-3.0-or-later（GPL 第 3 版或任一后续版本），不提供担保。
补丁涉及的 SoloX 原有部分保留 MIT 版权、许可和免责全文。以 2026-12-30 的修改说明
为准，本仓库没有代上游或第三方重新授权，也不是上游官方发行版。

## Installed separately / 另行安装

- [pymobiledevice3](https://pypi.org/project/pymobiledevice3/11.83.0/) 11.83.0
  declares `GPL-3.0-or-later` in its package metadata. The iOS 27 probe and
  battery collector import its APIs in the same Python process. It is installed
  separately, not vendored. To accommodate the GPL conditions for a combined
  work, the new source is offered under GPL-3.0-or-later, not MIT-only.
  If you convey a covered combination, comply with the applicable GPL terms
  including notices, modification dates and Corresponding Source. Installing
  the dependency separately does not itself resolve redistribution rights.
- [tidevice](https://pypi.org/project/tidevice/0.9.7/) 0.9.7, MIT,
  `Copyright (c) 2021 Alibaba`. The local baseline also includes a modified
  copy under `solox/public/iosperf/`. Its [MIT notice](LICENSES/tidevice-MIT.txt)
  is included here. The upstream folder contains further material, e.g.
  `plistlib2.py` identifies Python standard-library code; verify its version
  and PSF notices before redistributing that folder.
- Direct dependency families (installed by pip, not included here): Flask,
  Jinja2, Werkzeug and psutil (BSD-3-Clause); xlwt and xlrd (BSD); logzero,
  pyfiglet, Flask-SocketIO, python-engineio, python-socketio, setuptools and
  pytest (MIT); requests, fire and optional Playwright (Apache-2.0);
  packaging (Apache-2.0 OR BSD-2-Clause); tqdm (MPL-2.0 AND MIT).
  OpenCV is Apache-2.0; opencv-python includes MIT packaging code and
  platform-specific third-party notices. Check the actual wheels and their
  transitive dependencies if distributing them.

iOS 27 模块在同一进程直接导入 pymobiledevice3 11.83.0，其元数据明确为 GPL-3.0-or-later。
该依赖由用户另装。若对外分发构成组合作品的版本，须按适用的 GPL 条款提供相应源码、
声明和修改信息。单独安装依赖不能替代对再分发权利的核实。

## Local inputs, not shipped / 仅在本地提供

- The user supplies the official GitHub source archive. Its `highstock.js`
  (Highstock 10.1.0) and `gray.js` (Highcharts theme 10.0.0) reference
  [Highsoft's separate license](https://www.highcharts.com/license).
  Neither asset nor a license to use or redistribute it is supplied here.
  The upstream web UI uses them. Verify rights for the intended use, including
  commercial or internal use, before using that UI. Do not assume redistribution
  of a combined build is permitted.
- Other upstream assets include Tabler, ApexCharts 3.35.3 and html2canvas
  (MIT headers), highlight.js (BSD-3-Clause), jQuery, Select2, Socket.IO,
  SweetAlert2, styles, icons and images. Verify individual terms and notices.
  Some generated offline reports embed third-party styles and scripts.
- The assembler skips both `solox/public/adb/` and `solox/public/scrcpy/`,
  including the platform binaries and accompanying DLLs. Obtain Android
  SDK Platform-Tools and optional scrcpy separately under their own terms.
  No Android SDK, scrcpy, SDL, FFmpeg or libusb binaries are distributed.

本仓库不分发上游图表库、图片、设备工具或其二进制依赖。请在使用网页前确认
Highsoft 等第三方许可适用于你的使用场景。组装目录仅供本地使用；发布整包或
含内嵌资源的报告前须另行核实授权、许可兼容性及源码义务，并清理设备与应用数据。
