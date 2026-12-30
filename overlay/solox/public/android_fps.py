"""Android app FPS and Jank. A sampling window belongs to one device, app and layer."""

from dataclasses import dataclass
import re
import shlex
import subprocess
import time

from solox.public.adb import adb


def _dumpsys(device, *args):
    # adb joins its command arguments before handing them to the *device* shell.
    # Avoid the host shell altogether, quote every argument for the device once.
    return subprocess.run(
        [adb.adb_path, "-s", device, "shell", shlex.join(("dumpsys", *args))],
        check=True, timeout=3, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", errors="replace",
    ).stdout


def _activity(component):
    package, _, name = component.partition("/")
    if name.startswith("."):
        name = package + name
    return package, name


def focused_activity(windows, package):
    if re.search(r"\bm(?:Awake|ScreenOnFully)=false\b", windows):
        return None
    focus = re.search(r"(?m)^\s*mCurrentFocus=(.*)$", windows)
    if not focus:
        focus = re.search(r"(?m)^\s*mFocusedApp=(.*)$", windows)
    if focus:
        component = re.search(r"(?:^|\s)([\w.]+/[\w.$]+)(?=[\s}]|$)", focus[1])
        if component and _activity(component[1])[0] == package:
            return _activity(component[1])
    return None


def layer_names(listing, activity):
    """Only buffer candidates for this activity; never ActivityRecord, input or background."""
    surfaces, windows = [], []
    for line in listing.splitlines():
        name = line.strip()
        if name.startswith("RequestedLayerState{"):
            wrapped = re.match(r"RequestedLayerState\{(.+?#\d+)(?:\s|})", name)
            if not wrapped:
                continue
            name = wrapped[1]
        # Hex view/window token, then either a SurfaceView or the window component.
        match = re.fullmatch(
            r"(?:[a-fA-F0-9]+\s+)?(?:(SurfaceView)(?:\s*-\s*|\s+|\[))?"
            r"([\w.]+/[\w.$]+)\]?(?:\(BLAST\))?(?:#\d+)?", name)
        if match and _activity(match[2]) == activity:
            (surfaces if match[1] else windows).append(name)
    # The UI window is not a proxy for a Flutter SurfaceView that failed to report.
    return sorted(surfaces or windows, key=lambda x: "(BLAST)" not in x)


def latency_stamps(output):
    """Column two is actualPresentTime. A period alone is not a measurement."""
    rows = output.strip().splitlines()
    if not rows or not rows[0].isdigit() or int(rows[0]) <= 0:
        return ()
    times = set()
    for row in rows[1:]:
        fields = row.split()
        if len(fields) == 3 and all(field.isdecimal() for field in fields):
            stamp = int(fields[1])
            if 0 < stamp < (1 << 63) - 1:
                times.add(stamp)
    return tuple(sorted(times))


def gfx_stamps(output, activity):
    """HWUI mode: select only the requested window and completed VSYNCs by header."""
    matched = False
    columns = {}
    times = set()
    for row in output.splitlines():
        row = row.strip()
        if row.startswith("Window:"):
            matched = _activity(row[7:].strip().split("#")[0].split(" ")[0]) == activity
            columns = {}
        elif matched and row.startswith("Flags,"):
            columns = {name.strip(): i for i, name in enumerate(row.split(","))}
        elif matched and row.startswith("0,"):
            fields = row.split(",")
            try:
                stamp = int(fields[columns["Vsync"]])
                end = int(fields[columns["FrameCompleted"]])
            except (KeyError, IndexError, ValueError):
                continue
            if 0 < stamp <= end < (1 << 63) - 1:
                times.add(stamp)
    return tuple(sorted(times))


@dataclass(frozen=True)
class Snapshot:
    source: str
    stamps: tuple[int, ...]
    at: float


def snapshot(device, package, surfaceview):
    windows = _dumpsys(device, "window", "displays")
    if "mCurrentFocus=" not in windows:
        # Older releases put the focused window in the windows section.
        windows += "\n" + _dumpsys(device, "window", "windows")
    activity = focused_activity(windows, package)
    if not activity:
        return None
    if not surfaceview:
        stamps = gfx_stamps(_dumpsys(device, "gfxinfo", package, "framestats"), activity)
        return Snapshot("/".join(activity), stamps, time.monotonic()) if stamps else None

    candidates = layer_names(_dumpsys(device, "SurfaceFlinger", "--list"), activity)
    best = None
    for layer in candidates:
        if best and "(BLAST)" in best.source and "(BLAST)" not in layer:
            break
        stamps = latency_stamps(_dumpsys(device, "SurfaceFlinger", "--latency", layer))
        if stamps and (not best or stamps[-1] > best.stamps[-1]):
            best = Snapshot(layer, stamps, time.monotonic())
    return best


class FPSMonitor:
    """One synchronous window per call; no background thread or shared last value."""

    # SurfaceFlinger retains ~128 frames. Sample within that at 120/144/240 Hz.
    POLL = 0.4

    def __init__(self, device_id, package_name, frequency=1.0, jank_threshold=166,
                 surfaceview=True, **kwargs):
        if frequency <= 0:
            raise ValueError("FPS sample duration must be positive")
        self.device = device_id
        self.package = package_name
        self.frequency = frequency
        self.surfaceview = surfaceview
        self.threshold_ns = jank_threshold * 1_000_000
        self.previous = None
        self.history = []

    def _read(self):
        try:
            return snapshot(self.device, self.package, self.surfaceview)
        except (OSError, subprocess.SubprocessError):
            return None

    def _jank(self, new):
        # Preserve SoloX's 166 ms warm-up, then >2x the previous three intervals
        # AND >83.3 ms. Do not bridge idle polls, a new layer or a lost window.
        if not new:
            self.history.clear()
        total = 0
        for stamp in new:
            if self.history:
                gap = stamp - self.history[-1]
                if gap >= self.POLL * 1e9:
                    self.history.clear()
                elif len(self.history) < 4:
                    total += gap > self.threshold_ns
                else:
                    total += gap > 83_300_000 and gap * 3 > 2 * (self.history[-1] - self.history[0])
            self.history = self.history[-3:] + [stamp]
        return total

    def start(self):
        self.started = time.monotonic()
        if self.previous is None or self.started - self.previous.at >= self.POLL:
            self.history.clear()
            self.previous = self._read()

    def stop(self):
        baseline = self.previous
        deadline = (baseline.at if baseline else self.started) + self.frequency
        count = jank = 0
        while self.previous and self.previous.at < deadline:
            last = self.previous
            time.sleep(max(0, min(last.at + self.POLL, deadline) - time.monotonic()))
            current = self._read()
            # A missing anchor means the ring rolled over, reset, or was rebuilt.
            # Never count the replacement buffer's history as this window's frames.
            if not current or current.source != last.source or last.stamps[-1] not in current.stamps:
                self.previous = None
                self.history.clear()
                break
            new = [stamp for stamp in current.stamps if stamp > last.stamps[-1]]
            count += len(new)
            jank += self._jank(new)
            self.previous = current
        if not self.previous:
            time.sleep(max(0, deadline - time.monotonic()))
            return None, None
        elapsed = self.previous.at - baseline.at
        return round(count / elapsed, 2), jank

    def sample(self):
        self.start()
        return self.stop()
