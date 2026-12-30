"""Run from the assembled directory with python -m ios27_probe."""

import argparse
import asyncio
import json
import sys
import time
from importlib.metadata import version
from pathlib import Path

from . import legacy
from .device import installed, lockdown, select_usb, usb_devices
from .sampling import probe


async def run(args, emit):
    if args.command == "devices":
        ids = [d.serial for d in await usb_devices()]
        emit("devices", usb=ids)
        return bool(ids)
    if args.command == "apps":
        serial = select_usb(await usb_devices(), args.udid)
        async with lockdown(serial) as client:
            apps = await installed(client)
            emit("apps", ios=client.product_version, apps=apps)
        return bool(apps)
    if args.command == "legacy":
        return legacy.inspect(args.udid, emit)
    return await probe(args.udid, args.bundle, args.seconds, args.mount_ddi, emit)


def main():
    parser = argparse.ArgumentParser(prog="python -m ios27_probe", description="SoloX iOS 27 USB 单机单 App 验证")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("devices", help="列出 USB 设备")
    for mode, help_text in (("legacy", "逐项检查 tidevice"), ("apps", "列出用户应用和版本"),
                            ("sample", "验证 DDI、隧道、DVT 和五项指标")):
        command = commands.add_parser(mode, help=help_text)
        command.add_argument("--udid", help="仅在 USB 设备唯一时可省略")
        if mode == "sample":
            command.add_argument("--bundle", required=True, help="精确的 bundle ID")
            command.add_argument("--seconds", type=int, default=65, help="每次尝试的采样秒数，默认 65")
            command.add_argument("--mount-ddi", action="store_true", help="允许下载并挂载缺失的 DDI")
    args = parser.parse_args()
    if args.command == "sample" and args.seconds < 1:
        parser.error("--seconds 必须大于零")
    root = Path(__file__).resolve().parents[1] / "reports-ios27"
    root.mkdir(exist_ok=True, mode=0o700)
    path = root / f"{args.command}-{time.time_ns()}.jsonl"
    print(f"记录：{path}", file=sys.stderr)
    with path.open("x", encoding="utf-8") as report:
        def emit(event, **data):
            line = json.dumps(dict(event=event, time_ns=time.time_ns(), **data),
                              ensure_ascii=False, allow_nan=False)
            print(line, file=report, flush=True)
            print(line, flush=True)

        emit("start", command=args.command, pymobiledevice3=version("pymobiledevice3"),
             tidevice=version("tidevice"))
        try:
            complete = asyncio.run(run(args, emit))
        except KeyboardInterrupt:
            emit("interrupted")
            return 130
        except Exception as exc:
            emit("error", error=f"{type(exc).__name__}: {exc}")
            return 1
        return 0 if complete else 2


if __name__ == "__main__":
    sys.exit(main())
