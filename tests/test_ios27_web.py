"""Offline integration: real Flask routes and report files, no USB or adb."""

import asyncio
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from solox.public import ios27

DEVICE, APP = "usb-test-27", "com.example.test"
FIELDS = ("cpu", "mem", "network", "fps", "gpu")


def row(index, pid=7, tx=100, rx=500):
    return dict(elapsed_s=index, cores=6, pid=pid, app_cpu_pct=1.5 if pid else None,
                system_cpu_pct=12, footprint_mib=128.75 if pid else None,
                display_fps=0, device_gpu_pct=20, up_kib=tx, down_kib=rx)


async def inventory(device):
    return dict(status=1, ios27=True, ios27_battery=True, deviceids=[DEVICE], devices=[DEVICE],
                device_detail=dict(name="Test iPhone", version="27.0", brand="Apple"),
                pkgnames=[APP], apps={APP: dict(name="Test App", version="1")})


@pytest.fixture
def web(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(sys.modules, "solox.public.adb", SimpleNamespace(adb=SimpleNamespace(adb_path="unused")))
    from solox.web import app
    from solox.view import apis, pages
    from solox.public import apm, common

    files = common.File()
    manager = ios27.IOS27(files)
    for module in (apis, pages, apm):
        monkeypatch.setattr(module, "f", files)
    for module in (apis, apm):
        monkeypatch.setattr(module, "ios27", manager)
    monkeypatch.setattr(ios27, "inventory", inventory)
    yield app, manager, files
    manager.close()


def start(client, targets=FIELDS):
    return client.post("/apm/initialize", data=dict(collector="ios27", device=DEVICE,
                       pkgname=APP, targets=list(targets))).get_json()


def stop(client, token):
    return client.post("/apm/create/report", data=dict(collector="ios27", run=token)).get_json()


def read(client, token, after=0):
    return client.post("/apm/ios27/samples", data=dict(run=token, after=after)).get_json()


def test_apm_and_late_writes(web, monkeypatch):
    from solox.public.apm import CPU, Memory, Network, FPS, GPU, iosPerformance

    app, manager, files = web
    seen, released = [], []
    ready = threading.Event()

    async def stream(device, bundle, emit):
        seen.append(emit)
        for data in [row(1), row(2, tx=101.5, rx=504), row(2, tx=500), row(3, tx=3, rx=505),
                     row(4, pid=0), row(5, pid=11), row(6, pid=11, tx=100, rx=501)]:
            emit("sample", **data)
        ready.set()
        try:
            await asyncio.Future()
        finally:
            released.append(True)
            emit("sample", **row(7, tx=10000))

    monkeypatch.setattr(ios27, "stream", stream)
    client = app.test_client()
    assert client.get("/device/info?platform=iOS").json["ios27"]
    first = start(client)["run"]
    assert ready.wait(2)
    assert start(client)["status"] == 0
    points = read(client, first)["samples"]
    assert len(points) == 6
    assert [x["upflow"] for x in points] == [None, 1.5, None, None, None, 0]
    assert [x["downflow"] for x in points] == [None, 4, 1, None, None, 1]
    assert read(client, first, 6)["samples"] == []
    perf = iosPerformance(APP, DEVICE)
    assert perf.getPerformance(perf.network) == (1, 0)
    for _ in range(3):
        args = dict(platform="iOS", device=DEVICE, pkgname=APP, run=first)
        for target in FIELDS:
            res = client.get("/apm/" + target, query_string=args).json
            assert res["status"] == 1 and res["seq"] == 6
        for cls, method, expected in [
            (CPU, "getCpuRate", (1.5, 12)), (Memory, "getProcessMemory", (128.75, None)),
            (Network, "getNetWorkData", (0, 1)), (FPS, "getFPS", (0, None)), (GPU, "getGPU", 20)
        ]:
            assert getattr(cls(pkgName=APP, deviceId=DEVICE, platform="iOS"), method)() == expected
    saved = stop(client, first)
    assert saved["state"] == "closed" and released == [True]
    scene = saved["scene"]
    assert stop(client, first)["scene"] == scene
    assert files.readLog(scene, "upflow.log")[1] == [1.5, 0]
    assert files.readJson(scene)["observed"]["upflow"] == 2
    assert files._setiOSPerfs(scene)["flow_recv"] == "6.00 KiB"
    report = Path(files.report_dir) / scene
    assert (report / "report.html").exists()
    assert not list(Path(files.report_dir).glob("*.log"))
    ready.clear()
    second = start(client, ["cpu"])["run"]
    assert ready.wait(2)
    seen[0]("sample", **row(15))
    assert not read(client, first)["status"] and not stop(client, first)["status"]
    stale = client.get("/apm/cpu", query_string=args).json
    assert not stale["status"] and stale["appCpuRate"] is None
    saved2 = stop(client, second)
    assert saved2["scene"] != scene and released == [True, True]
    assert files.readLog(saved2["scene"], "cpu_sys.log")[1] == [12] * 6
    assert files.readLog(scene, "cpu_sys.log")[1] == [12] * 6
    assert files._setiOSPerfs(saved2["scene"])["flow_recv"] == "—"
    assert not (Path(files.report_dir) / saved2["scene"] / "gpu.log").exists()


@pytest.mark.parametrize("failure", ["preflight", "silence", "disconnect", "cancel"])
def test_failed_start_or_disconnect(web, monkeypatch, failure):
    app, manager, files = web
    client = app.test_client()
    ready = threading.Event()

    async def fail(device, bundle, emit):
        if failure == "preflight":
            raise RuntimeError("DDI missing")
        if failure == "disconnect":
            emit("sample", **row(1))
            raise ConnectionError("USB disconnected")
        if failure == "silence":
            manager.current.last_sample -= 50
        ready.set()
        await asyncio.Future()

    monkeypatch.setattr(ios27, "stream", fail)
    token = start(client)["run"]
    if failure == "cancel":
        assert ready.wait(2)
        stop(client, token)
    manager.current.thread.join(timeout=2)
    error = read(client, token)
    assert error["state"] == "failed" and error["msg"]
    assert bool(error["scene"]) == (failure == "disconnect")
    if error["scene"]:
        assert "USB disconnected" in files.readJson(error["scene"])["error"]
    assert not manager.current.thread.is_alive()


def test_partial_data_without_pid_or_core_count(web, monkeypatch):
    app, manager, files = web
    ready = threading.Event()

    async def stream(device, bundle, emit):
        emit("sample", **dict(row(1, pid=None), cores=None, system_cpu_pct=None))
        ready.set()
        await asyncio.Future()

    monkeypatch.setattr(ios27, "stream", stream)
    client = app.test_client()
    token = start(client)["run"]
    assert ready.wait(2)
    result = read(client, token)
    assert not result["active_pid"] and result["samples"][0]["totalPass"] is None
    args = dict(platform="iOS", deviceid=DEVICE, pkgname=APP, run=token)
    missing = client.get("/apm/collect", query_string=dict(args, target="memory")).json
    assert not missing["status"] and missing["totalPass"] is None
    scene = stop(client, token)["scene"]
    values = files._setiOSPerfs(scene)
    assert values["cpuAppRate"] == values["totalPassAvg"] == values["flow_send"] == "—"
    assert values["fps"] == "0.00 FPS"
    request = dict(platform="iOS", scene=scene, target="fps")
    assert client.get("/apm/log", query_string=request).json["fps"][0]["y"] == 0


def test_legacy_routing(web, monkeypatch):
    from solox.view import apis
    from solox.public import apm

    app, manager, files = web
    client = app.test_client()
    monkeypatch.setattr(manager, "discover", lambda *a: None)
    monkeypatch.setattr(apis.d, "getDeviceInfoByiOS", lambda: ["legacy"])
    monkeypatch.setattr(apis.d, "getPkgnameByiOS", lambda device: ["legacy.app"])
    monkeypatch.setattr(apis.d, "getDdeviceDetail", lambda **kw: dict(version="16.6"))
    monkeypatch.setattr(apm.iosPerformance, "getPerformance", lambda self, kind: (1, 2))
    assert client.get("/device/info?platform=iOS").json["pkgnames"] == ["legacy.app"]
    args = dict(platform="iOS", device="legacy", model="normal", pkgname="legacy.app", process="")
    assert client.get("/apm/cpu", query_string=args).json["systemCpuRate"] == 2
    monkeypatch.setattr(apis.d, "getIdbyDevice", lambda *a: "android")
    monkeypatch.setattr(apm.CPU, "getAndroidCpuRate", lambda *a: (7, 8))
    args.update(platform="Android", process="17:demo")
    assert client.get("/apm/cpu", query_string=args).json["appCpuRate"] == 7
