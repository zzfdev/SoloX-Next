"""Offline USB shapes, failures, and battery-only / mixed report round trips."""

import asyncio
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import xlrd

from solox.public import ios27, ios27_battery as battery
from test_ios27_web import DEVICE, FIELDS, read, row, start, stop, web


@pytest.mark.parametrize("level, source, pack, expected", [
    (0, {"Temperature": 0}, None, (0, 0)),
    (100, {"CurrentCapacity": 3900}, {"BatteryData": {"Temperature": 2512}}, (100, 25.12)),
    (None, {"CurrentCapacity": 83, "MaxCapacity": 100, "Temperature": -205}, None, (83, -2.05)),
    (False, {"CurrentCapacity": 83, "MaxCapacity": 3500, "Temperature": 2450}, None, (None, 24.5)),
    (101, {"CurrentCapacity": 48}, {"BatteryData": {"ThermalState": 2}}, (None, None)),
    (45, {"Temperature": float("nan")}, None, (45, None)),
])
def test_battery_units(level, source, pack, expected):
    phone = AsyncMock()
    phone.get_value.return_value = level
    diag = AsyncMock()
    diag.ioregistry.side_effect = [source, pack]
    readings = []

    def emit(event, **values):
        readings.append((values["level"], values["temperature"]))
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(battery.sample(phone, diag, emit))
    assert readings == [expected]
    assert diag.ioregistry.await_count == (1 if pack is None else 2)


def test_temperature_timeout_does_not_stop_level(monkeypatch):
    monkeypatch.setattr(battery, "TIMEOUT", 0.01)
    monkeypatch.setattr(battery, "INTERVAL", 0.01)
    phone, diag = AsyncMock(), AsyncMock()
    phone.get_value.side_effect = [42, 41, 40]
    readings = []

    async def diagnostic(ioclass):
        if ioclass == "IOPMPowerSource":
            return {}
        if len(readings) == 0:
            return {"BatteryData": {"Temperature": 3200}}
        await asyncio.Future()

    def emit(event, **values):
        readings.append((values["level"], values["temperature"]))
        if len(readings) == 3:
            raise asyncio.CancelledError

    diag.ioregistry.side_effect = diagnostic
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(asyncio.wait_for(battery.sample(phone, diag, emit), timeout=1))
    assert readings == [(42, 32), (41, None), (40, None)]
    assert [call.kwargs["ioclass"] for call in diag.ioregistry.await_args_list] == [
        "IOPMPowerSource", "AppleSmartBatteryPack", "AppleSmartBatteryPack"]


@pytest.mark.parametrize("opening_timeout", [False, True])
def test_cancel_releases_diagnostics_and_phone(monkeypatch, opening_timeout):
    from ios27_probe import device
    from pymobiledevice3.services import diagnostics

    phone = AsyncMock(product_version="27.0")
    phone.get_value.return_value = 62
    events = []

    @asynccontextmanager
    async def lockdown(serial):
        assert serial == DEVICE
        try:
            yield phone
        finally:
            events.append("phone closed")

    class Diagnostics:
        def __init__(self, client):
            assert client is phone

        async def __aenter__(self):
            if opening_timeout:
                await asyncio.Future()
            return self

        async def __aexit__(self, *args):
            events.append("diagnostics closed")

        async def ioregistry(self, **kwargs):
            return {"Temperature": 2500}

    def emit(event, **values):
        events.append((values["level"], values["temperature"]))
        raise asyncio.CancelledError

    monkeypatch.setattr(device, "lockdown", lockdown)
    monkeypatch.setattr(diagnostics, "DiagnosticsService", Diagnostics)
    monkeypatch.setattr(battery, "TIMEOUT", 0.02)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(asyncio.wait_for(battery.poll(DEVICE, emit), timeout=1))
    assert events == (["diagnostics closed", (62, None), "phone closed"] if opening_timeout else
                      [(62, 25), "diagnostics closed", "phone closed"])


@pytest.mark.parametrize("level,temp", [(0, 25.12), (50, None), (None, -1.25)])
def test_battery_only_and_exports(web, monkeypatch, level, temp):
    from solox.public.apm import Battery

    app, manager, files = web
    ready = threading.Event()
    released = []

    async def poll(device, emit):
        try:
            emit("battery", level=level, temperature=temp)
            ready.set()
            await asyncio.Future()
        finally:
            released.append(device)
            emit("battery", level=1, temperature=1)

    monkeypatch.setattr(battery, "poll", poll)
    client = app.test_client()
    token = start(client, ["battery"])["run"]
    assert ready.wait(2)
    args = dict(platform="iOS", device=DEVICE, run=token)
    for _ in range(3):
        data = client.get("/apm/battery", query_string=args).json
        assert (data["level"], data["temperature"]) == (level, temp)
    assert Battery(DEVICE, "iOS").getBattery() == (level, temp)
    manager.current.last_battery -= 13
    assert read(client, token)["battery"] is None
    assert client.get("/apm/battery", query_string=args).json["status"] == 0
    scene = stop(client, token)["scene"]
    assert released == [DEVICE]
    report = Path(files.report_dir) / scene
    html = (report / "report.html").read_text()
    summary = files._setiOSPerfs(scene)
    assert summary["batteryLevel"] == ("—" if level is None else f"{level}%")
    assert summary["batteryTeml"] == ("—" if temp is None else f"{temp:.2f} °C")
    assert "Final: " + summary["batteryTeml"] in html and "Final: " + summary["batteryLevel"] in html
    assert "batteryCurrent" not in html and "batteryVoltage" not in html
    response = client.get("/apm/export/report", query_string=dict(platform="iOS", scene=scene)).json
    book = xlrd.open_workbook(response["path"])
    for key, value, unit in [("battery_level", level, "%"), ("battery_tem", temp, "°C")]:
        if value is None:
            assert key not in book.sheet_names() and not (report / (key + ".log")).exists()
        else:
            sheet = book.sheet_by_name(key)
            assert sheet.nrows == 2 and unit in sheet.cell_value(0, 1)
            assert sheet.cell_value(1, 1) == value == files.readLog(scene, key + ".log")[1][0]


def test_optional_battery_failure_and_old_report(web, monkeypatch):
    app, manager, files = web
    ready = threading.Event()

    async def stream(device, bundle, emit):
        emit("sample", **row(1))
        await asyncio.sleep(.35)
        emit("sample", **row(2, tx=102))
        ready.set()
        await asyncio.Future()

    async def unavailable(device, emit):
        raise TimeoutError

    monkeypatch.setattr(ios27, "stream", stream)
    monkeypatch.setattr(battery, "poll", unavailable)
    client = app.test_client()
    scenes = []
    for targets in [FIELDS, (*FIELDS, "battery")]:
        ready.clear()
        token = start(client, targets)["run"]
        assert ready.wait(2)
        result = read(client, token)
        assert result["windows"] == 2
        if "battery" in targets:
            assert result["battery"]["level"] is None and result["battery"]["temperature"] is None
        saved = stop(client, token)
        assert saved["state"] == "closed"
        scene = saved["scene"]
        scenes.append(scene)
        assert files.readLog(scene, "upflow.log")[1] == [2]
        assert not list((Path(files.report_dir) / scene).glob("battery*.log"))
        if "battery" not in targets:
            assert 'id="chart-battery"' not in (Path(files.report_dir) / scene / "report.html").read_text()
    response = client.get("/compare_analysis", query_string=dict(
        platform="iOS", scene1=scenes[0], scene2=scenes[1], lan="cn"))
    assert response.status_code == 200 and b'id="chart-battery"' not in response.data
