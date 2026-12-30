from dataclasses import make_dataclass

import pytest
from pymobiledevice3.services.dvt.instruments.network_monitor import (
    ConnectionDetectionEvent,
    ConnectionUpdateEvent,
)

from ios27_probe.metrics import Metrics, network_counters


@pytest.fixture
def metrics():
    # Deliberately use a non-canonical attribute order.
    result = Metrics(make_dataclass("Attrs", ["physFootprint", "pid", "cpuUsage"]))
    result.target(7)
    return result


def test_separate_warmup_and_units(metrics):
    for _ in range(2):
        metrics.sysmon({"Processes": {"7": [1572864, 7, 120], 8: [4096, 8, 1]}})
        metrics.graphics({"CoreAnimationFramesPerSecond": 0, "Device Utilization %": 2.5})
        metrics.sysmon({"CPUCount": 6, "SystemCPUUsage": {"CPU_TotalLoad": 300}})
        sample = metrics.drain({"7": {"net.tx.bytes": 2048, "net.rx.bytes": 512}})
        if _ == 0:
            assert all(sample[k] is None for k in (
                "app_cpu_pct", "system_cpu_pct", "footprint_mib", "display_fps", "device_gpu_pct"))
    assert sample["app_cpu_pct"] == 20
    assert sample["system_cpu_pct"] == 50
    assert sample["footprint_mib"] == 1.5
    assert sample["display_fps"] == 0
    assert sample["device_gpu_pct"] == 2.5
    assert (sample["up_kib"], sample["down_kib"]) == (2, 0.5)
    assert metrics.drain(None)["display_fps"] is None


@pytest.mark.parametrize("row", [
    {}, {1: [0, 1, 0]}, {7: [0, 8, 0]}, {7: [0, 7]},
    {7: [None, 7, float("nan")]}, {7: [False, 7, -1]}, {7: {"pid": 8, "cpuUsage": 20}},
])
def test_bad_or_wrong_process_is_not_zero_or_last_process(metrics, row):
    metrics.sysmon({"CPUCount": 4, "Processes": {7: [1, 7, 0]}})
    metrics.sysmon({"Processes": {7: [20, 7, 20]}})
    metrics.sysmon({"Processes": row})
    sample = metrics.drain(None)
    assert sample["app_cpu_pct"] is sample["footprint_mib"] is None


def test_cores_and_missing_gpu(metrics):
    for _ in range(2):
        metrics.sysmon({"CPUCount": 0, "Processes": {7: [0, 7, 0]}})
        metrics.graphics({"CoreAnimationFramesPerSecond": 60})
    sample = metrics.drain(None)
    assert sample["app_cpu_pct"] is sample["device_gpu_pct"] is None
    assert sample["cpu_usage_raw"] == sample["footprint_mib"] == 0


def test_network_no_fallback_to_unrelated_or_delta():
    assert network_counters({7: {"net.tx.bytes": 0, "net.rx.bytes.delta": 11},
                             8: {"net.rx.bytes": 1024}}, 7) == {"up_kib": 0, "down_kib": None}
    assert network_counters({7: {"pid": 6, "net.tx.bytes": 1}}, 7)["up_kib"] is None


def test_network_ownership_and_restart(metrics):
    def detected(pid):
        return ConnectionDetectionEvent(None, None, 1, pid, 0, 0, 10, 0)

    update = ConnectionUpdateEvent(0, 123, 0, 456, 0, 0, 0, 0, 0, 10, 12345)
    assert metrics.network_event(update) is None
    metrics.network_event(detected(7))
    for _ in range(2):
        assert metrics.network_event(update)["tx_bytes"] == 456
    sample = metrics.drain(None)
    assert sample["matched_updates"] == 2 and sample["up_kib"] is None
    metrics.network_event(detected(8))
    assert metrics.network_event(update) is None
    metrics.network_event(detected(7))
    metrics.target(9)
    assert metrics.network_event(update) is None
    metrics.sysmon({"Processes": {9: [1, 9, 0]}})
    assert metrics.drain(None)["footprint_mib"] is None
