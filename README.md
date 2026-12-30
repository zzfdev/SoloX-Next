# SoloX-Next

[中文说明](README.zh.md) · [Upstream v2.9.3](https://github.com/smart-test-ti/SoloX/tree/v2.9.3) · [Licensing](THIRD_PARTY_NOTICES.md)

SoloX-Next is an **unofficial source extension** to SoloX for profiling mobile
apps. It adds an iOS 27 USB collector and revises Android frame measurements.
Use it locally with your own copy of SoloX. This is not an official release,
a PyPI package or a prebuilt app.

| Area | What changes |
| --- | --- |
| Android FPS & jank | Match the focused activity and its buffer layer, including Android 16-style SurfaceView/BLAST entries. Count new presents over elapsed time. Discard broken windows, stale polls and overlapping requests. |
| iOS 27 USB | One device, one foreground app and one capture per local server. Sample app/system CPU, memory footprint, display FPS, device GPU and process network traffic. Optionally collect device battery level and temperature on a separate timer. |
| Reports | Preserve measured zeroes and exclude missing samples. View live and historical charts. Save offline iOS 27 HTML and export measured series to Excel (.xls). |

## Run from source

Use Git and **CPython 3.12**. Commands below use a POSIX shell. On Windows
use `py -3.12 -m venv .venv` and `.\.venv\Scripts\Activate.ps1` in PowerShell.
Native Windows device support has not been verified.

1. Download the [official v2.9.3 source tar.gz](https://github.com/smart-test-ti/SoloX/archive/refs/tags/v2.9.3.tar.gz)
   separately. Use the GitHub source archive, not a ZIP, the PyPI sdist or a
   working checkout. Keep it outside this repository. The original web UI
   uses separately licensed Highcharts/Highstock assets. Check the
   [third-party terms](THIRD_PARTY_NOTICES.md) for your use before running it.
2. From the **SoloX-Next** root, substitute your archive path:

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python assemble.py /path/to/SoloX-2.9.3.tar.gz
python -m pip install -r requirements-ios27.txt
python -m pip check
python run.py
```

For Android only, install `requirements.txt` instead of `requirements-ios27.txt`.
Install Android SDK Platform-Tools separately and put `adb` on PATH. Optional
recording/mirroring requires a separate `scrcpy` on PATH. The assembly step is
offline. Pip normally needs package-index access; with a complete wheelhouse
use `python -m pip install --no-index --find-links /path/to/wheels -r requirements-ios27.txt`.

3. Open [Android](http://127.0.0.1:50003/?platform=Android&lan=en) or
   [iOS](http://127.0.0.1:50003/?platform=iOS&lan=en). Choose the device,
   app and metrics. Start capture, exercise the app, then stop to save the
   report. Press Ctrl+C to exit. Use `python run.py --port 5050` if needed.
   The launcher binds to loopback only. Do not expose the development server.

### What the numbers mean

- **Android:** enable USB debugging and authorize this computer. Keep the
  target app focused. Leave SurfaceView enabled for SurfaceFlinger timing;
  turn it off to request HWUI `gfxinfo` frame statistics. An unchanged valid
  buffer can yield 0 FPS. Missing focus, unsupported layers or lost history
  yield no reading. The collector does not infer app FPS from refresh rate.
- **iOS 27 only:** pair and unlock one USB device. Enable Developer Mode and
  prepare the personalized Developer Disk Image with a compatible Xcode.
  Keep the selected user app open. The web collector will not pair, mount
  an image or start the app. It does not add support for iOS 17–26.
  Display FPS and GPU are device-wide. Network intervals start after a
  baseline and reset on PID/counter changes. Low-frequency battery readings
  may be unavailable independently of performance samples.

Optional CLI probe (five performance groups, no battery; run in `runtime/`):

```sh
cd runtime
python -m ios27_probe --help
python -m ios27_probe devices
python -m ios27_probe apps
python -m ios27_probe sample --bundle com.example.app --seconds 65
```

Replace the example bundle ID. Stop the web capture first. The CLI checks for
an existing image by default; `--mount-ddi` explicitly allows downloading and
mounting a missing image. Reports in `runtime/report/` and probe records in
`runtime/reports-ios27/` may contain device identifiers and app information.
Keep them private. To rebuild, move the entire `runtime/` outside this
checkout first; assembly deliberately refuses to overwrite it.

## Reproduction and tests

`assemble.py` checks the 79 selected upstream runtime files against a fixed
SHA-256 digest of paths and contents, skips the ADB and scrcpy bundles,
applies [the integration patch](patches/integration.patch) to nine files,
verifies the result, then copies [the source overlay](overlay/). Assembly
uses Python, Git and the supplied archive. It needs no upstream checkout,
device or network. Changes under `overlay/` take effect on reassembly.
The project is run from source; `pip install solox` installs the upstream project.

From the repository root, with the virtual environment active:

```sh
python -m pip install -r requirements-test.txt
cd runtime
python -m pytest -q ../tests
```

Optional Chrome tests, from `runtime/` with Google Chrome installed:

```sh
python -m pip install playwright==1.66.1
python -m pytest -q ../tests/android_fps_browser.py ../tests/ios27_browser.py
```

This snapshot passed 59 offline tests and two local Chrome scenarios with
simulated device data on macOS / Python 3.12. The tests cover frame parsing,
session isolation, DVT replay, missing samples and report exports. They do
not validate physical device compatibility, accuracy against Instruments,
all Android vendor layers, sustained network accounting or legacy devices.

## License

New contributions: **[GPL-3.0-or-later](LICENSE)**. Original SoloX code:
**[MIT](LICENSES/SoloX-MIT.txt)**, Copyright (c) 2022 ~ now SoloX . Rafa Chen.
The iOS collector directly imports the separately installed GPL-licensed
pymobiledevice3 11.83.0. See [licenses and provenance](THIRD_PARTY_NOTICES.md)
before redistribution. This repository does not ship the upstream web assets,
device binaries, assembled application or private reports.
