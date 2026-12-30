"""Android FPS regression tests. Never invoke adb or touch the user's reports."""
import shlex
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest


APP = 'com.example.fps'
ACTIVITY = (APP, APP + '.MainActivity')
COMPONENT = '/'.join(ACTIVITY)
FOCUS = f'mCurrentFocus=Window{{abcd u0 {COMPONENT}}}'
LAYER = f'abc123 SurfaceView[{COMPONENT}](BLAST)#125'
LISTING = f"""RequestedLayerState{{def456 {COMPONENT}#53 parentId=43}}
RequestedLayerState{{Background for abc123 SurfaceView[{COMPONENT}]#126 parentId=125}}
RequestedLayerState{{abc123 SurfaceView[{COMPONENT}]#124 parentId=53 z=1}}
RequestedLayerState{{{LAYER} parentId=124}}
RequestedLayerState{{def456 ActivityRecordInputSink {APP}/.MainActivity#49 parentId=43 z=-1}}
RequestedLayerState{{ActivityRecord{{abc u0 {APP}/.MainActivity t7}}#43 parentId=42}}"""


@pytest.fixture
def af(monkeypatch):
    monkeypatch.setitem(sys.modules, "solox.public.adb", SimpleNamespace(adb=SimpleNamespace(adb_path="unused")))
    from solox.public import android_fps
    return android_fps


def test_android16_and_legacy_layer_identity(af):
    foreign = LISTING.replace(APP, APP + ".other")
    assert af.focused_activity(FOCUS, APP) == ACTIVITY
    assert af.focused_activity('mCurrentFocus=Window{abc u0 NotificationShade}\n'
                               f'mFocusedApp=ActivityRecord{{u0 {APP}/.MainActivity}}', APP) is None
    assert af.focused_activity(FOCUS + '\nmAwake=false', APP) is None
    assert af.layer_names(foreign + '\n' + LISTING, ACTIVITY) == [
        LAYER, f'abc123 SurfaceView[{COMPONENT}]#124']
    assert af.layer_names(foreign, ACTIVITY) == []
    assert af.layer_names(LISTING.replace('MainActivity', 'Other'), ACTIVITY) == []
    for name in [f'SurfaceView - {APP}/.MainActivity#0', f'SurfaceView[{COMPONENT}]',
                 f'{COMPONENT}#0', COMPONENT]:
        assert af.layer_names(name, ACTIVITY) == [name]


def test_android16_adb_arguments_and_real_columns(af, monkeypatch):
    calls = []
    name = LAYER.replace("MainActivity", "MainActivity$Page")
    output = iter([FOCUS.replace("MainActivity", "MainActivity$Page"),
                   "RequestedLayerState{" + name + " parentId=42}",
                   "11111111\n0 0 0\n4 900 5\n6 9223372036854775807 9\n4 900 5\n7 950 8\n"])
    def run(argv, **kw):
        assert not kw.get("shell")
        assert argv[1:4] == ["-s", "usb", "shell"]
        calls.append(shlex.split(argv[4]))
        return SimpleNamespace(stdout=next(output))
    monkeypatch.setattr(af.subprocess, "run", run)
    snap = af.snapshot("usb", APP, True)
    assert snap.source == name and snap.stamps == (900, 950)
    assert calls[-1] == ["dumpsys", "SurfaceFlinger", "--latency", name]
    assert not af.latency_stamps("8333333\n0 0 0\n")
    assert not af.latency_stamps("8333333\n")
    assert af.gfx_stamps(f"""Window: {COMPONENT}
Flags,FrameTimelineVsyncId,IntendedVsync,Vsync,InputEventId,FrameCompleted,
0,1,100,110,0,150,
0,2,200,210,0,9223372036854775807,
Window: {APP}/.Other
Flags,IntendedVsync,Vsync,FrameCompleted,
0,333,444,555,
""", ACTIVITY) == (110,)


def test_window_rolling_ring_high_refresh_and_static(af, monkeypatch):
    # A 144 Hz stream loses frames if the 128-entry ring is read only once a second.
    clock = SimpleNamespace(now=0.)
    def sleep(seconds):
        clock.now += seconds
    monkeypatch.setattr(af, 'time', SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    monitor = af.FPSMonitor("usb", APP)
    def read():
        end = 500 + round(min(1., clock.now) * 144)
        return af.Snapshot(LAYER, tuple(i * 6_944_444 for i in range(end-127, end+1)), clock.now)
    monkeypatch.setattr(monitor, "_read", read)
    assert monitor.sample() == (144, 0)
    assert clock.now == pytest.approx(1.)
    assert monitor.sample() == (0, 0)
    assert clock.now == pytest.approx(2.)
    monkeypatch.setattr(monitor, "_read", lambda: None)
    assert monitor.sample() == (None, None)
    assert clock.now == pytest.approx(3.)


@pytest.mark.parametrize("replacement", [None, "layer", "reset", "overrun"])
def test_bad_interval_is_missing_and_rebases(af, monkeypatch, replacement):
    clock = SimpleNamespace(now=0.)
    def sleep(seconds):
        clock.now += seconds
    monkeypatch.setattr(af, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    monitor = af.FPSMonitor("usb", APP)
    bad = {None: None, 'layer': af.Snapshot('Other', (100, 200), .4),
           'reset': af.Snapshot(LAYER, (11,), .4), 'overrun': af.Snapshot(LAYER, (300, 400), .4)}
    values = iter([af.Snapshot(LAYER, (100,), 0.), bad[replacement],
                   af.Snapshot('New', (1, 2), 1.), af.Snapshot('New', (1, 2, 3), 1.4),
                   af.Snapshot('New', (2, 3, 4), 1.8), af.Snapshot('New', (3, 4, 5), 2.2)])
    monkeypatch.setattr(monitor, "_read", lambda: next(values))
    assert monitor.sample() == (None, None)
    assert monitor.sample() == (2.5, 0)  # 3 frames / 1.2 s, not the configured duration


def test_jank_continuity(af):
    monitor = af.FPSMonitor("usb", APP)
    assert monitor._jank([i * 1_000_000 for i in (1, 17, 33, 49)]) == 0
    assert monitor._jank([149_000_000]) == 1
    assert monitor._jank([]) == 0
    assert monitor._jank([1_000_000_000, 1_010_000_000, 2_000_000_000]) == 0
    assert monitor._jank([2_170_000_000]) == 1


@pytest.fixture
def web(af, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    from solox.web import app
    from solox.view import apis, pages
    from solox.public import apm, common
    files = common.File()
    for module in (apis, pages, apm):
        monkeypatch.setattr(module, "f", files)
    monkeypatch.setattr(apis, "_fps_run", apis.AndroidFpsRun())
    monkeypatch.setattr(apis.d, "getIdbyDevice", lambda device, platform: device)
    monkeypatch.setattr(common.Scrcpy, "stop_record", lambda: None)
    monkeypatch.setattr(apis.Battery, "recoverBattery", lambda self: None)
    monkeypatch.setattr(apis.Network, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(apis.Network, "setAndroidNet", lambda self, wifi: (0, 0))
    monkeypatch.setattr(apis.Disk, "setCurrentDisk", lambda self: None)
    return app, files


def start(client, files):
    token = client.post("/apm/initialize", data={"platform": "Android"}).json["fps_run"]
    files.record_net("pre", 0, 0)
    return dict(platform="Android", device="usb", pkgname=APP, model="normal", surv="true", fps_run=token)


def stop(client, args):
    return client.get("/apm/create/report", query_string=dict(
        platform="Android", model="normal", devices="usb", app=APP, process="",
        record_switch="false", thermal_switch="false", wifi_switch="true", cores=1,
        fps_run=args["fps_run"])).json


@pytest.mark.parametrize("samples,avg,jank", [
    ([(None, None), (0, 0), (120.5, 1), (None, None)], "60.25 FPS", "1"),
    ([(None, None)], "—", "—"),
])
def test_android_report(web, af, monkeypatch, samples, avg, jank):
    app, files = web
    client = app.test_client()
    rows = iter(samples)
    monkeypatch.setattr(af.FPSMonitor, "sample", lambda self: next(rows))
    args = start(client, files)
    for fps, count in samples:
        result = client.get("/apm/fps", query_string=args).json
        assert result == dict(status=int(fps is not None), fps=fps, jank=count)
    assert stop(client, args)["status"] == 1
    scene, = Path(files.report_dir).glob("apm_*")
    summary = files._setAndroidPerfs(scene.name)
    assert (summary["fps"], summary["jank"]) == (avg, jank)
    log = client.get("/apm/log", query_string=dict(
        platform="Android", target="fps", scene=scene.name)).json
    assert [v["y"] for v in log["fps"]] == [v for v, _ in samples if v is not None]
    assert [v["y"] for v in log["jank"]] == [v for _, v in samples if v is not None]


def test_stop_drops_late_and_overlapping_samples(web, af, monkeypatch):
    app, files = web
    first = start(app.test_client(), files)
    pending, release = threading.Event(), threading.Event()
    def sample(self):
        pending.set()
        assert release.wait(5)
        return 65, 2
    monkeypatch.setattr(af.FPSMonitor, "sample", sample)
    result = []
    def read():
        result.append(app.test_client().get("/apm/fps", query_string=first).json)
    thread = threading.Thread(target=read)
    thread.start()
    client = app.test_client()
    try:
        assert pending.wait(2)
        assert client.get("/apm/fps", query_string=first).json["fps"] is None
        assert stop(client, first)["status"] == 1
        second = start(client, files)
    finally:
        release.set()
        thread.join(3)
    assert result[0]["expired"]
    assert not list(Path(files.report_dir).rglob("fps.log"))
    assert client.get("/apm/fps", query_string=first).json["expired"]
    assert stop(client, first)["status"] == 0
    assert client.get("/apm/fps", query_string=second).json["fps"] == 65
    for key, value in (("pkgname", "com.other"), ("device", "other"), ("surv", "false")):
        assert client.get("/apm/fps", query_string={**second, key: value}).json["expired"]
