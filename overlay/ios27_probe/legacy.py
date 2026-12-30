"""Run tidevice checks independently so even a stuck legacy service is bounded."""

import json
import subprocess
import sys
from contextlib import closing

import tidevice


class InspectDevice(tidevice.Device):
    # 0.9.7 start_service normally tries to mount an old DDI on service failure.
    # Preserve the first service error and never pair or remove trust records.
    start_service = tidevice.Device._unsafe_start_service

    def pair(self):
        raise RuntimeError("请先在系统中配对设备")

    def delete_pair_record(self):
        raise RuntimeError("配对记录无效，请先在系统中处理")


def serials():
    return [d.udid for d in tidevice.Usbmux().device_list() if d.conn_type == "usb"]


def apps(device):
    with closing(device.installation) as proxy:
        return [app["CFBundleIdentifier"] for app in proxy.iter_installed(app_type="User")]


def instruments(device):
    with closing(device.connect_instruments()):
        return "connected"


def battery(device):
    values = device.get_io_power()["Diagnostics"]["IORegistry"]
    return {key: values[key] for key in ("Temperature", "InstantAmperage", "Voltage")}


CHECKS = {
    "device_name": lambda device: device.get_value("DeviceName", no_session=True),
    "product_version": lambda device: device.get_value("ProductVersion", no_session=True),
    "apps": apps,
    "screen": lambda device: device.screen_info(),
    "battery_raw": battery,
    "storage": lambda device: device.storage_info(),
    "instruments": instruments,
}


def check(name, udid):
    if name == "devices":
        return serials()
    device = InspectDevice(udid=udid, usbmux=tidevice.Usbmux())
    if device.info.conn_type != "usb":
        raise RuntimeError("目标设备不在 USB 上")
    return CHECKS[name](device)


def inspect(udid, emit):
    complete = True
    for name in ("devices", *CHECKS):
        try:
            output = subprocess.run(
                [sys.executable, "-m", "ios27_probe.legacy", name, udid or ""],
                timeout=15, capture_output=True, text=True, check=True,
            )
            result = json.loads(output.stdout)
        except subprocess.TimeoutExpired:
            result = {"error": "timeout (15 s)"}
        except (ValueError, subprocess.CalledProcessError) as exc:
            result = {"error": str(exc)}
        if "error" in result or result.get("value") in (None, "", [], {}):
            complete = False
        emit("legacy", name=name, **result)
        if name == "devices":
            ids = result.get("value", [])
            if udid is None and len(ids) == 1:
                udid = ids[0]
            if udid not in ids:
                raise RuntimeError("请检查 tidevice USB 列表并指定唯一 --udid")
    emit("legacy", name="install", skipped="不执行安装；需要单独真机验收")
    return complete


if __name__ == "__main__":
    try:
        value = check(*sys.argv[1:])
        print(json.dumps({"value": value}, ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
