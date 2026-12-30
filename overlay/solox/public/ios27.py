"""One iOS 27 USB capture per SoloX server. HTTP handlers only read snapshots."""

import asyncio
import atexit
import json
import os
import secrets
import tempfile
import threading
import time
from collections import deque
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path

from solox.public import ios27_battery

# Keep the optional dependency off the Android and legacy import paths.
GROUPS = {
    "cpu": ("appCpuRate", "systemCpuRate"),
    "mem": ("totalPass",),
    "fps": ("fps",),
    "gpu": ("gpu",),
    "network": ("upflow", "downflow"),
    "battery": ("level", "temperature"),
}
LOGS = dict(appCpuRate="cpu_app", systemCpuRate="cpu_sys", totalPass="mem_total",
            fps="fps", gpu="gpu", upflow="upflow", downflow="downflow",
            level="battery_level", temperature="battery_tem")


async def inventory(udid=None):
    from ios27_probe.device import installed, opened, usb_devices, create_using_usbmux

    devices = await usb_devices()
    if not devices:
        return {"status": 0, "msg": "没有找到 USB 设备，请连接数据线并解锁。"}
    serials = [d.serial for d in devices]
    serial = udid or serials[0]
    if serial not in serials:
        raise ValueError("USB 设备已断开")
    client = await create_using_usbmux(serial=serial, connection_type="USB", autopair=False)
    async with opened(client) as phone:
        version = phone.product_version
        if version.split(".")[0] != "27":
            return None
        if not phone.paired:
            raise ValueError("请解锁手机并信任此电脑。")
        apps = await installed(phone)
        detail = dict(brand="Apple", name=phone.product_type, version=version,
                      serialno="••••" + serial[-4:], wifiadr="—", cpu_cores="—", physical_size="—")
        return dict(status=1, ios27=True, ios27_battery=True, deviceids=serials, devices=serials,
                    device_detail=detail, pkgnames=sorted(apps), apps=apps)


async def stream(device, bundle, emit):
    from ios27_probe.device import session, select_usb, usb_devices
    from ios27_probe.sampling import collect

    serial = select_usb(await usb_devices(), device)
    async with session(serial, bundle, False, emit) as dvt:
        await collect(dvt, bundle, float("inf"), emit)


class Capture:
    def __init__(self, files, device, app, targets):
        self.files = files
        self.device = device
        self.app = app
        self.fields = [key for name in targets for key in GROUPS[name]]
        self.battery_only = targets == {"battery"}
        self.battery = None
        self.performance = None
        self.windows = 0
        self.token = secrets.token_hex(16)
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.work, daemon=True, name="SoloX-iOS27")
        self.state = "starting"
        self.stage = "USB"
        self.error = ""
        self.scene = None
        self.samples = deque(maxlen=180)
        self.last_sample = self.last_read = self.last_battery = time.monotonic()
        self.previous = {}
        self.pid = None
        self.sequence = 0
        self.last_elapsed = -1
        self.observed = dict.fromkeys(self.fields, 0)
        self.details = {}
        self.directory = Path(tempfile.mkdtemp(prefix=".ios27-", dir=Path(files.report_dir).parent))

    def emit(self, event, **row):
        with self.lock:
            if self.state not in ("starting", "running"):
                return
            if event == "stage":
                self.stage = row["name"]
                if "ios" in row:
                    self.details["version"] = row["ios"]
                if "app" in row:
                    self.details["app_version"] = row["app"].get("version")
            elif event == "process_change":
                self.previous.clear()
            elif event == "battery" and "level" in self.fields:
                self.last_battery = time.monotonic()
                if self.battery_only:
                    self.last_sample = self.last_battery
                    self.windows += 1
                self.battery = self.record(row)
            elif event == "sample" and row["elapsed_s"] > self.last_elapsed:
                self.accept(row)

    def accept(self, row):
        self.last_elapsed = row["elapsed_s"]
        self.last_sample = time.monotonic()
        if self.pid != row["pid"]:
            self.previous.clear()
            self.pid = row["pid"]
        # NetworkStatistics supplies cumulative, per-process KiB. The first
        # reading and a decrease are new baselines, never a zero-size interval.
        data = dict(appCpuRate=row["app_cpu_pct"], systemCpuRate=row["system_cpu_pct"],
                    totalPass=row["footprint_mib"], fps=row["display_fps"], gpu=row["device_gpu_pct"])
        for field, key in (("upflow", "up_kib"), ("downflow", "down_kib")):
            value = row[key] if self.pid else None
            previous = self.previous.get(field)
            data[field] = None
            if value is not None:
                if previous is not None and value >= previous:
                    data[field] = value - previous
                self.previous[field] = value
        self.windows += 1
        if row["cores"]:
            self.details["cores"] = row["cores"]
        self.performance = self.record(data)

    def record(self, data):
        # Battery and DVT have different clocks. A point only contains fields
        # actually queried in this window; repeated HTTP reads never log again.
        now = datetime.now()
        timestamp = now.strftime("%H:%M:%S.%f")
        point = {}
        for key in self.fields:
            if key not in data:
                continue
            value = data[key]
            if value is not None:
                if key not in GROUPS["network"]:
                    value = round(value, 4)
                path = self.directory / (LOGS[key] + ".log")
                self.files.add_log(path, timestamp, value, signed=key == "temperature")
                self.observed[key] += 1
            point[key] = value
        self.sequence += 1
        sample = dict(seq=self.sequence, time=int(now.timestamp() * 1000), **point)
        self.samples.append(sample)
        self.state = "running"
        return sample

    async def monitor_battery(self):
        try:
            await ios27_battery.poll(self.device, self.emit)
        except Exception:
            self.emit("battery", level=None, temperature=None)
        if self.battery_only:
            raise ConnectionError("未能继续读取电量和电池温度，请检查 USB 连接")

    async def run(self):
        with self.lock:
            if self.state == "stopping":
                return
        task = asyncio.create_task(self.monitor_battery() if self.battery_only else
                                   stream(self.device, self.app, self.emit))
        optional = None
        try:
            while not task.done():
                await asyncio.wait([task], timeout=0.2)
                now = time.monotonic()
                with self.lock:
                    if self.state == "stopping":
                        return
                    if self.performance and "level" in self.fields and optional is None:
                        optional = asyncio.create_task(self.monitor_battery())
                    if now - self.last_read > 60:
                        raise TimeoutError("网页已停止轮询，采集已自动结束")
                    if now - self.last_sample > (40 if not self.samples else 12):
                        raise TimeoutError("未收到新样本，请检查 USB、解锁和开发者模式")
            await task
            raise ConnectionError("采样通道已关闭")
        finally:
            tasks = [task, optional] if optional else [task]
            for pending in tasks:
                if not pending.done():
                    pending.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def work(self):
        try:
            asyncio.run(self.run())
        except Exception as exc:
            with self.lock:
                message = str(exc).replace(self.device, "iPhone")
                self.error = f"{self.stage} · {type(exc).__name__}: {message}"
        with self.lock:
            self.state = "stopping"
        # HTTP stop/read must stay bounded while rendering a large report.
        try:
            if any(self.observed.values()):
                self.publish()
            else:
                self.error = self.error or "没有有效样本，未生成报告。请打开目标 App 后重试。"
                if not any(self.directory.iterdir()):
                    self.directory.rmdir()
        except Exception as exc:
            self.error = f"生成报告失败：{exc}"
        finally:
            with self.lock:
                self.state = "failed" if self.error else "closed"

    def publish(self):
        # Publish the whole directory at once; never move shared root logs.
        stamp = time.strftime("%Y-%m-%d-%H-%M-%S")
        name = f"apm_{stamp}_{self.token[:8]}"
        info = dict(app=self.app, icon="", platform="iOS", model="normal", devices="iOS " +
                    self.details.get("version", "27") + " · ••••" + self.device[-4:], ctime=stamp,
                    video=0, ios27=True, error=self.error, windows=self.windows,
                    observed=self.observed, **self.details)
        (self.directory / "result.json").write_text(json.dumps(info), encoding="utf-8")
        os.rename(self.directory, Path(self.files.report_dir) / name)
        self.scene = name
        self.files.make_ios27_html(name)

    def stop(self):
        with self.lock:
            if self.state in ("starting", "running"):
                self.state = "stopping"
        self.thread.join(timeout=6)
        return self.read(self.sequence)

    def read(self, after):
        with self.lock:
            self.last_read = time.monotonic()
            return dict(status=int(not self.error), state=self.state, msg=self.error,
                        stage=self.stage, scene=self.scene, run=self.token, active_pid=bool(self.pid),
                        windows=self.windows, battery=self.battery if self.last_read - self.last_battery <= 12 else None,
                        samples=[p for p in self.samples if p["seq"] > after])


class IOS27:
    def __init__(self, files):
        self.files = files
        self.lock = threading.Lock()
        self.current = None
        self.known = set()
        atexit.register(self.close)

    def discover(self, device=None):
        if find_spec("pymobiledevice3") is None or find_spec("ios27_probe") is None:
            return None
        try:
            async def lookup():
                return await asyncio.wait_for(inventory(device), timeout=20)
            data = asyncio.run(lookup())
        except Exception as exc:
            return dict(status=0, msg=f"USB 连接失败，请解锁并信任此电脑：{type(exc).__name__}")
        if data and data.get("ios27"):
            self.known.add(device or data["devices"][0])
        return data

    def start(self, device, app, targets):
        if not device or not app or not targets or not set(targets) <= GROUPS.keys():
            raise ValueError("请选择 USB 设备、App 和至少一项指标")
        if device not in self.known:
            info = self.discover(device)
            if not info or not info.get("ios27"):
                raise ValueError((info or {}).get("msg", "请选择已连接的 iOS 27 USB 设备"))
        with self.lock:
            if self.current and self.current.thread.is_alive():
                raise ValueError("已有采集任务或正在释放连接，请稍后重试。")
            capture = Capture(self.files, device, app, set(targets))
            self.current = capture
            capture.thread.start()
            return dict(status=1, run=capture.token)

    def resolve(self, token):
        capture = self.current
        if not capture or not token or capture.token != token:
            raise ValueError("采集任务已结束或已切换")
        return capture

    def latest(self, device, app, token=None, *, battery=False):
        capture = self.resolve(token) if token else self.current
        if capture is None or device != capture.device or (not battery and app != capture.app):
            raise ValueError("请先为该设备和 App 启动采集")
        with capture.lock:
            point = capture.battery if battery else capture.performance
            sampled = capture.last_battery if battery else capture.last_sample
            if (capture.state != "running" or not point or
                    time.monotonic() - sampled > (12 if battery else 5)):
                raise ValueError(capture.error or "暂无新样本")
            capture.last_read = time.monotonic()
            return point

    def close(self):
        if self.current and self.current.thread.is_alive():
            self.current.stop()
