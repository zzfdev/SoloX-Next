"""Decode DVT rows without turning absent measurements into zero."""

from math import isfinite

from pymobiledevice3.services.dvt.instruments.network_monitor import (
    ConnectionDetectionEvent,
    ConnectionUpdateEvent,
)


def number(value):
    if type(value) in (float, int) and isfinite(value) and value >= 0:
        return value
    return None


def pid_number(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    return value if type(value) is int and value > 0 else None


def for_pid(records, pid):
    """Both integer and plist string keys occur. Never use an arbitrary record."""
    if not pid or not isinstance(records, dict):
        return None
    row = records.get(pid, records.get(str(pid)))
    if isinstance(row, dict) and "pid" in row and pid_number(row["pid"]) != pid:
        return None
    return row


def network_counters(records, pid):
    # NetworkStatistics explicitly documents cumulative per-PID counters.
    row = for_pid(records, pid)
    if not isinstance(row, dict):
        row = {}
    tx, rx = (number(row.get(f"net.{direction}.bytes")) for direction in ("tx", "rx"))
    return {
        "up_kib": None if tx is None else tx / 1024,
        "down_kib": None if rx is None else rx / 1024,
    }


class Metrics:
    """One PID generation, one set of streams. drain() consumes each window once."""

    def __init__(self, process_attributes_cls):
        self.decode = process_attributes_cls
        self.cores = None
        self.system_seen = self.graphics_seen = False
        self.system = self.fps = self.gpu = None
        self.target(None)

    def target(self, pid):
        self.pid = pid
        self.process_seen = False
        self.app = self.memory = None
        self.serials = set()
        self.updates = 0

    def sysmon(self, row):
        if not isinstance(row, dict):
            return
        if "CPUCount" in row:
            self.cores = pid_number(row["CPUCount"])
        # These arrive in separate rows, in either order. Warm up independently.
        usage = row.get("SystemCPUUsage")
        if isinstance(usage, dict):
            if self.system_seen:
                self.system = number(usage.get("CPU_TotalLoad"))
            self.system_seen = True
        if "Processes" not in row:
            return
        self.app = self.memory = None
        values = for_pid(row["Processes"], self.pid)
        if isinstance(values, (list, tuple)):
            try:
                values = vars(self.decode(*values))
            except TypeError:  # Wrong attribute count; do not guess column offsets.
                return
        if not isinstance(values, dict):
            return
        if "pid" in values and pid_number(values["pid"]) != self.pid:
            return
        if self.process_seen:
            self.app = number(values.get("cpuUsage"))
            self.memory = number(values.get("physFootprint"))
        self.process_seen = True

    def graphics(self, row):
        if not isinstance(row, dict):
            return
        if self.graphics_seen:
            self.fps = number(row.get("CoreAnimationFramesPerSecond"))
            self.gpu = number(row.get("Device Utilization %"))
        self.graphics_seen = True

    def network_event(self, event):
        # A detection owns a serial; an update has no PID. Serial reuse and
        # process restarts invalidate the association. Preserve raw events only.
        if isinstance(event, ConnectionDetectionEvent):
            if type(event.serial_number) is not int or event.serial_number < 0:
                return
            self.serials.discard(event.serial_number)
            if self.pid and pid_number(event.pid) == self.pid:
                self.serials.add(event.serial_number)
        elif (isinstance(event, ConnectionUpdateEvent) and type(event.connection_serial) is int
              and event.connection_serial in self.serials):
            self.updates += 1
            return dict(pid=self.pid, serial=event.connection_serial, device_time=event.time,
                        tx_bytes=number(event.tx_bytes), rx_bytes=number(event.rx_bytes))

    def drain(self, network):
        def per_core(value):
            if value is not None and self.cores:
                return value / self.cores
            return None

        sample = dict(
            pid=self.pid, cores=self.cores, cpu_usage_raw=self.app,
            cpu_total_load_raw=self.system, app_cpu_pct=per_core(self.app),
            system_cpu_pct=per_core(self.system),
            footprint_mib=None if self.memory is None else self.memory / 2**20,
            display_fps=self.fps, device_gpu_pct=self.gpu,
            matched_updates=self.updates, **network_counters(network, self.pid),
        )
        self.app = self.system = self.memory = self.fps = self.gpu = None
        self.updates = 0
        return sample
