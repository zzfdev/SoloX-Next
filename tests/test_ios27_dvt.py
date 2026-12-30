"""Exercise the installed service wrappers with a fake DTX transport (no device)."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

from ios27_probe.sampling import collect


class Replay:
    def __init__(self):
        self.connect = AsyncMock()
        self.dtx = SimpleNamespace(ctx={}, open_channel=self.open_channel, register_service=Mock())
        self.control = SimpleNamespace(process_identifier_for_bundle_identifier_=AsyncMock(
            side_effect=[11, 11, 0, 27, 27]))
        self.sysmon = SimpleNamespace(messages=asyncio.Queue(), start=AsyncMock(), stop=AsyncMock(),
                                      set_config_=AsyncMock())
        self.graphics = SimpleNamespace(events=asyncio.Queue(), stop_sampling=AsyncMock(),
                                        start_sampling_at_time_interval_=AsyncMock())
        self.monitor = SimpleNamespace(events=asyncio.Queue(), start_monitoring=AsyncMock(),
                                       stop_monitoring=AsyncMock())
        self.stats = SimpleNamespace(start_sampling_for_pids_=AsyncMock(),
                                     stop_sampling_for_pids_=AsyncMock(),
                                     sample_attributes_for_pids_=AsyncMock(side_effect=self.counter))
        self.sysmon.messages.put_nowait(("plist", []))  # Tap acknowledgement
        self.n = 0

    async def open_channel(self, *args):
        return {
            "ProcessControlService": self.control,
            "DeviceInfoService": SimpleNamespace(
                sysmon_process_attributes=AsyncMock(return_value=["cpuUsage", "pid", "physFootprint"]),
                sysmon_system_attributes=AsyncMock(return_value=[])),
            "TapService": self.sysmon,
            "GraphicsService": self.graphics,
            "NetworkMonitorService": self.monitor,
            "NetworkStatisticsService": self.stats,
        }[args[-1].__name__]

    async def counter(self, attrs, pids):
        pid, = pids
        self.n += 1
        for _ in range(2):
            self.sysmon.messages.put_nowait(("plist", [
                {"CPUCount": 4, "SystemCPUUsage": {"CPU_TotalLoad": 100}},
                {"Processes": {pid: [20, pid, 2**20]}},
            ]))
            self.graphics.events.put_nowait({"CoreAnimationFramesPerSecond": 60, "Device Utilization %": 0})
        address = bytes(4)
        self.monitor.events.put_nowait((1, [address, address, 1, pid, 0, 0, pid, 0]))
        self.monitor.events.put_nowait((2, [0, 150, 0, 300, 0, 0, 0, 0, 0, pid, self.n]))
        # Deliver push messages before returning this call's counter reply.
        await asyncio.sleep(0)
        return {pid: {"net.tx.bytes": self.n * 1024, "net.rx.bytes": 0}}


def test_dvt_reuses_channels_and_rebinds_only_pid_counters():
    dvt = Replay()
    log = []
    result = asyncio.run(collect(dvt, "com.example.demo", 3.5,
                                 lambda event, **data: log.append((event, data))))
    samples = [data for event, data in log if event == "sample"]
    assert [s["pid"] for s in samples] == [11, None, 27, 27]
    assert [s["up_kib"] for s in samples] == [2, None, None, 5]
    assert [s["footprint_mib"] for s in samples] == [1, None, None, 1]
    assert result["observed"]["device_gpu_pct"] > 0
    assert result["matched_updates"] > 0
    assert [data["tx_bytes"] for event, data in log if event == "connection_update"] == [300] * 5
    assert dvt.control.process_identifier_for_bundle_identifier_.await_args_list == [
        call("com.example.demo")] * 5
    assert dvt.stats.start_sampling_for_pids_.await_args_list == [call([11]), call([27])]
    assert dvt.stats.stop_sampling_for_pids_.await_args_list == [call([11]), call([27])]
    for rpc in (dvt.sysmon.start, dvt.sysmon.stop, dvt.monitor.start_monitoring,
                dvt.monitor.stop_monitoring, dvt.graphics.stop_sampling):
        rpc.assert_awaited_once()


def test_cancel_releases_subscriptions():
    async def cancel():
        dvt = Replay()
        task = asyncio.create_task(collect(dvt, "com.example.demo", 60, lambda *a, **k: None))
        await asyncio.sleep(0)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        assert task.cancelled()
        dvt.stats.stop_sampling_for_pids_.assert_awaited_once_with([11])
        dvt.sysmon.stop.assert_awaited_once()
        dvt.monitor.stop_monitoring.assert_awaited_once()
        dvt.graphics.stop_sampling.assert_awaited_once()
        assert len(asyncio.all_tasks()) == 1

    asyncio.run(cancel())
