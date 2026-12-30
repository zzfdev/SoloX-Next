"""Optional, low-frequency iPhone battery readings, independent of DVT."""

import asyncio
from contextlib import AsyncExitStack
from math import isfinite

INTERVAL = 5
TIMEOUT = 2


def percentage(value):
    # Only an explicit percentage or a confirmed 100-unit scale is accepted.
    return value if type(value) is int and 0 <= value <= 100 else None


def celsius(raw):
    # IOPMPowerSource and AppleSmartBatteryPack both use hundredths of °C.
    if type(raw) in (float, int) and -5000 <= raw <= 10000 and isfinite(raw):
        return raw / 100
    return None


async def poll(serial, emit):
    from ios27_probe.device import lockdown, opened
    from pymobiledevice3.services.diagnostics import DiagnosticsService

    async with lockdown(serial) as phone, AsyncExitStack() as stack:
        if phone.product_version.split(".")[0] != "27":
            raise ValueError("需要 iOS 27 USB 设备")
        diagnostics = None
        try:
            diagnostics = await stack.enter_async_context(
                opened(DiagnosticsService(phone), TIMEOUT, subscription=True))
        except Exception:
            pass  # Lockdown can still supply the level without diagnostics.
        await sample(phone, diagnostics, emit)


async def sample(phone, diagnostics, emit):
    """Discover the temperature layout once. Never reuse a timed-out channel."""
    read_level = True
    use_source_level = False
    read_temperature = diagnostics is not None
    pack = False
    while True:
        level = temperature = None
        if read_level:
            try:
                async with asyncio.timeout(TIMEOUT):
                    level = percentage(await phone.get_value(
                        domain="com.apple.mobile.battery", key="BatteryCurrentCapacity"))
            except Exception:
                pass
            if level is None:
                read_level = False
                use_source_level = diagnostics is not None

        if read_temperature or use_source_level:
            try:
                async with asyncio.timeout(TIMEOUT):
                    if not pack or use_source_level:
                        source = await diagnostics.ioregistry(ioclass="IOPMPowerSource") or {}
                        if use_source_level:
                            if source.get("MaxCapacity") == 100:
                                level = percentage(source.get("CurrentCapacity"))
                            use_source_level = level is not None
                        if read_temperature and not pack:
                            temperature = celsius(source.get("Temperature"))
                            pack = source.get("Temperature") is None
                    if read_temperature and pack:
                        battery = await diagnostics.ioregistry(ioclass="AppleSmartBatteryPack") or {}
                        temperature = celsius((battery.get("BatteryData") or {}).get("Temperature"))
                    read_temperature = temperature is not None
            except Exception:
                read_temperature = use_source_level = False
        emit("battery", level=level, temperature=temperature)
        if not (read_level or read_temperature or use_source_level):
            return
        await asyncio.sleep(INTERVAL)
