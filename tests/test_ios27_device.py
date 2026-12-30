import asyncio
import json
import subprocess
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pymobiledevice3.exceptions import AlreadyMountedError
from pymobiledevice3.usbmux import MuxDevice

from ios27_probe import device, legacy, sampling

USB = MuxDevice(1, "12-34", "USB")
WIFI = MuxDevice(2, "12-34", "Network")
APP = "com.example.demo"


def test_usb_only_and_unambiguous():
    assert device.select_usb([WIFI, USB], "1234") == "12-34"
    for devices, wanted in (([WIFI], None), ([USB], "other"),
                            ([USB, MuxDevice(3, "56", "USB")], None)):
        with pytest.raises(device.PrerequisiteError):
            device.select_usb(devices, wanted)


@pytest.mark.parametrize("before,after,allow,success", [
    (True, False, True, True), (False, True, False, False),
    (False, True, True, True), (False, False, True, False),
])
def test_ddi(monkeypatch, before, after, allow, success):
    rsd = object()
    mount = AsyncMock(side_effect=AlreadyMountedError() if after else None)
    monkeypatch.setattr(device, "auto_mount", mount)
    monkeypatch.setattr(device, "mounted", AsyncMock(side_effect=[before, after]))
    if success:
        asyncio.run(device.ensure_ddi(rsd, allow))
    else:
        with pytest.raises(device.PrerequisiteError):
            asyncio.run(device.ensure_ddi(rsd, allow))
    if not before and allow:
        mount.assert_awaited_once_with(rsd, replace=False)
    else:
        mount.assert_not_awaited()


@pytest.fixture
def rig(monkeypatch):
    trace = []
    client = SimpleNamespace(product_version="27.0.1", paired=True,
                             get_developer_mode_status=AsyncMock(return_value=True))
    rsd = SimpleNamespace(udid=USB.serial, product_version="27.0.1")

    @asynccontextmanager
    async def resource(kind, obj):
        trace.append("+" + kind)
        try:
            yield obj
        finally:
            trace.append("-" + kind)

    async def create(*, serial, connection_type, autopair):
        assert serial == USB.serial and connection_type == "USB" and not autopair
        return resource("usb", client)

    def tunnel(*, serial, autopair):
        assert serial == USB.serial and not autopair
        return resource("tunnel", rsd)

    monkeypatch.setattr(device, "create_using_usbmux", create)
    monkeypatch.setattr(device, "installed", AsyncMock(return_value={APP: {}}))
    monkeypatch.setattr(device, "PreferredRsdTunnel", tunnel)
    monkeypatch.setattr(device, "DvtProvider", lambda r: resource("dvt", object()))
    monkeypatch.setattr(device, "mounted", AsyncMock(return_value=True))
    monkeypatch.setattr(device.usbmux, "list_devices", AsyncMock(return_value=[USB]))
    return client, rsd, trace


@pytest.mark.parametrize("failure", ["version", "pairing", "developer", "bundle", "udid", "rsd_ios"])
def test_failed_preflight_releases_without_dvt(rig, failure):
    client, rsd, trace = rig
    if failure == "version":
        client.product_version = "16.6"
    elif failure == "pairing":
        client.paired = False
    elif failure == "developer":
        client.get_developer_mode_status.return_value = False
    elif failure == "udid":
        rsd.udid = "WRONG"
    elif failure == "rsd_ios":
        rsd.product_version = "27.0"
    bundle = "com.example" if failure == "bundle" else APP
    with pytest.raises(device.PrerequisiteError):
        asyncio.run(sampling.probe(None, bundle, 1, False, Mock()))
    expected = ["+usb", "-usb"]
    if failure in ("udid", "rsd_ios"):
        expected.extend(["+tunnel", "-tunnel"])
    assert trace == expected


def test_reconnect_after_cleanup_and_no_cross_attempt_aggregation(rig, monkeypatch):
    _, _, trace = rig
    monkeypatch.setattr(sampling.asyncio, "sleep", AsyncMock())
    collect = AsyncMock(side_effect=[ConnectionError("unplugged"),
                                     dict(observed={"up_kib": 1}, network_events=1, matched_updates=0)])
    monkeypatch.setattr(sampling, "collect", collect)
    assert not asyncio.run(sampling.probe(None, APP, 1, False, Mock()))
    assert trace == ["+usb", "-usb", "+tunnel", "+dvt", "-dvt", "-tunnel"] * 2
    assert collect.await_args_list[0].args[0] is not collect.await_args_list[1].args[0]


def test_retry_does_not_follow_different_usb_device(rig, monkeypatch):
    _, _, trace = rig
    monkeypatch.setattr(sampling.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(sampling, "collect", AsyncMock(side_effect=TimeoutError))
    device.usbmux.list_devices.side_effect = [[USB], [USB], [MuxDevice(3, "other", "USB")]]
    with pytest.raises(device.PrerequisiteError):
        asyncio.run(sampling.probe(None, APP, 1, False, Mock()))
    assert trace.count("+tunnel") == trace.count("-tunnel") == 1


def test_legacy_read_only_guards(monkeypatch):
    device_stub = legacy.InspectDevice(udid="fake", usbmux=legacy.tidevice.Usbmux())
    from tidevice.exceptions import MuxServiceError
    failing = Mock(side_effect=MuxServiceError("unavailable"))
    monkeypatch.setattr(device_stub, "create_session", failing)
    mount = Mock()
    monkeypatch.setattr(device_stub, "mount_developer_image", mount)
    with pytest.raises(MuxServiceError):
        device_stub.start_service("unavailable")
    mount.assert_not_called()
    with pytest.raises(RuntimeError):
        device_stub.pair()
    with pytest.raises(RuntimeError):
        device_stub.delete_pair_record()


def test_legacy_timeout_does_not_hide_following_checks(monkeypatch):
    def run(argv, **kwargs):
        name, udid = argv[-2:]
        if name == "screen":
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        if name != "devices":
            assert udid == USB.serial
        value = [USB.serial] if name == "devices" else "data"
        return SimpleNamespace(stdout=json.dumps(dict(value=value)))

    monkeypatch.setattr(legacy.subprocess, "run", run)
    log = {}
    assert not legacy.inspect(None, lambda event, name, **data: log.update({name: data}))
    assert "timeout" in log["screen"]["error"]
    assert log["instruments"]["value"] == "data"
    assert "skipped" in log["install"]
