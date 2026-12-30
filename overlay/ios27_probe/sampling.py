"""One USB target, one tunnel and one DVT provider per attempt."""

import asyncio
from contextlib import AsyncExitStack, aclosing, asynccontextmanager

from pymobiledevice3.dtx.exceptions import DTXNsError
from pymobiledevice3.exceptions import DvtException, InvalidServiceError
from pymobiledevice3.services.dvt.instruments.graphics import Graphics
from pymobiledevice3.services.dvt.instruments.network_monitor import NetworkMonitor
from pymobiledevice3.services.dvt.instruments.network_statistics import NetworkStatistics
from pymobiledevice3.services.dvt.instruments.process_control import ProcessControl
from pymobiledevice3.services.dvt.instruments.sysmontap import Sysmontap

from .device import PrerequisiteError, opened, select_usb, session, usb_devices
from .metrics import Metrics, pid_number


FIELDS = ("app_cpu_pct", "system_cpu_pct", "footprint_mib", "display_fps",
          "device_gpu_pct", "up_kib", "down_kib")
UNSUPPORTED = (DvtException, InvalidServiceError, DTXNsError)


async def lookup(control, bundle):
    # This selector returns 0 when the app is not running. It needs no fuzzy
    # name/path matching, and is cheap enough to re-check every sampling window.
    async with asyncio.timeout(5):
        value = await control.process_identifier_for_bundle_identifier(bundle)
    if type(value) is int and value == 0:
        return None
    pid = pid_number(value)
    if pid is None:
        raise ValueError(f"invalid PID response: {value!r}")
    return pid


@asynccontextmanager
async def readers(streams):
    """Only drain existing push queues here. All DVT control RPCs stay serial."""
    async def consume(name, stream, callback):
        async for row in stream:
            callback(row)
        raise ConnectionError(f"{name} stream ended")

    tasks = [asyncio.create_task(consume(*args)) for args in streams]

    def check():
        for task in tasks:
            if task.done():
                task.result()

    try:
        yield check
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def collect(dvt, bundle, seconds, emit):
    async with AsyncExitStack() as stack:
        emit("stage", name="ProcessControl")
        control = await stack.enter_async_context(opened(ProcessControl(dvt)))
        pid = await lookup(control, bundle)
        emit("stage", name="Sysmontap")
        async with asyncio.timeout(12):
            tap = await Sysmontap.create(dvt, interval=500)
        tap = await stack.enter_async_context(opened(tap, subscription=True))
        metrics = Metrics(tap.process_attributes_cls)
        metrics.target(pid)
        streams = [("Sysmontap", tap, metrics.sysmon)]
        event_count = 0

        def on_event(event):
            nonlocal event_count
            if event is not None:
                event_count += 1
            update = metrics.network_event(event)
            if update is not None:
                emit("connection_update", **update)

        for cls, callback in ((Graphics, metrics.graphics), (NetworkMonitor, on_event)):
            emit("stage", name=cls.__name__)
            try:
                stream = await stack.enter_async_context(opened(cls(dvt), subscription=True))
            except UNSUPPORTED as exc:
                emit("unavailable", source=cls.__name__, error=str(exc))
            else:
                streams.append((cls.__name__, stream, callback))

        check = await stack.enter_async_context(readers(streams))
        counters = await stack.enter_async_context(AsyncExitStack())
        clock = asyncio.get_running_loop().time
        start = clock()
        last_sysmon = start
        counts = dict.fromkeys(FIELDS, 0)
        windows = matched = 0
        emit("ready", pid=pid, streams=[name for name, *_ in streams])
        # NetworkStatistics sends active requests. Stop the old subscription
        # before starting a new one; its provider discards the first stale reply.
        need_counters = True
        stats = None
        while clock() - start < seconds:
            if need_counters:
                need_counters = False
                stats = None
                if pid:
                    emit("stage", name="NetworkStatistics", pid=pid)
                    try:
                        gauge = NetworkStatistics(dvt, [pid])
                        stats = await counters.enter_async_context(opened(gauge, subscription=True))
                    except UNSUPPORTED as exc:
                        emit("unavailable", source="NetworkStatistics", error=str(exc))
            network = None
            if stats is None:
                await asyncio.sleep(1)
            else:
                try:
                    async with asyncio.timeout(2.5), aclosing(aiter(stats)) as iterator:
                        network = await anext(iterator)
                except TimeoutError:
                    emit("no_data", source="NetworkStatistics")
                except UNSUPPORTED as exc:
                    emit("unavailable", source="NetworkStatistics", error=str(exc))
                    await counters.aclose()
                    stats = None
            check()
            current = await lookup(control, bundle)
            if current != pid:
                emit("process_change", previous=pid, pid=current)
                await counters.aclose()
                pid = current
                metrics.target(pid)
                network = None
                need_counters = True
            sample = metrics.drain(network)
            elapsed = clock() - start
            windows += 1
            matched += sample["matched_updates"]
            for field in counts:
                counts[field] += sample[field] is not None
            emit("sample", elapsed_s=round(elapsed, 3), **sample)
            if sample["cpu_total_load_raw"] is not None:
                last_sysmon = clock()
            if clock() - last_sysmon > 8:
                raise TimeoutError("Sysmontap: 8 秒内没有系统 CPU 样本")
        return dict(elapsed_s=round(clock() - start, 3), windows=windows,
                    observed=counts, network_events=event_count, matched_updates=matched)


async def probe(udid, bundle, seconds, allow_mount, emit):
    # Pin the physical device even if it was initially selected implicitly.
    serial = select_usb(await usb_devices(), udid)
    for attempt in (1, 2):
        emit("attempt", index=attempt)
        try:
            if attempt > 1:
                select_usb(await usb_devices(), serial)
            async with session(serial, bundle, allow_mount, emit) as dvt:
                result = await collect(dvt, bundle, seconds, emit)
        except PrerequisiteError:
            raise
        except Exception as exc:
            if attempt == 2:
                raise
            emit("retry", error=f"{type(exc).__name__}: {exc}")
            await asyncio.sleep(2)
        else:
            emit("closed", attempts=attempt, **result)
            return all(result["observed"].values()) and result["matched_updates"] > 0
