"""USB discovery, preflight and resource ownership for pymobiledevice3 11.83."""

import asyncio
import sys
from contextlib import asynccontextmanager, suppress

from packaging.version import InvalidVersion, Version
from pymobiledevice3 import usbmux
from pymobiledevice3.exceptions import AlreadyMountedError
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.remote.rsd_tunnel import PreferredRsdTunnel
from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
from pymobiledevice3.services.installation_proxy import InstallationProxyService
from pymobiledevice3.services.mobile_image_mounter import PersonalizedImageMounter, auto_mount


class PrerequisiteError(RuntimeError):
    """Retrying without user action would not help."""


def select_usb(devices, udid):
    matches = [d for d in devices if d.is_usb and (udid is None or d.matches_udid(udid))]
    if len(matches) != 1:
        raise PrerequisiteError(f"匹配到 {len(matches)} 台 USB 设备，请检查数据线并指定唯一 --udid")
    return matches[0].serial


async def usb_devices():
    async with asyncio.timeout(8):
        return [d for d in await usbmux.list_devices() if d.is_usb]


@asynccontextmanager
async def opened(resource, timeout=12, *, subscription=False):
    """Bound each exit independently so a stuck service cannot strand the tunnel."""
    try:
        async with asyncio.timeout(timeout):
            value = await resource.__aenter__()
    except BaseException:
        # A sampling service can start streaming before __aenter__ finishes
        # (tap ACK, first gauge reply). A normal async with would skip stop.
        if subscription:
            with suppress(Exception):
                async with asyncio.timeout(5):
                    await resource.__aexit__(*sys.exc_info())
        raise
    try:
        yield value
    finally:
        async with asyncio.timeout(5):
            await resource.__aexit__(*sys.exc_info())


@asynccontextmanager
async def lockdown(udid):
    async with asyncio.timeout(12):
        client = await create_using_usbmux(serial=udid, connection_type="USB", autopair=False)
    async with opened(client) as connected:
        if not connected.paired:
            raise PrerequisiteError("设备未配对，请先解锁并信任本机")
        yield connected


async def installed(client):
    async with opened(InstallationProxyService(client)) as service:
        async with asyncio.timeout(20):
            apps = await service.get_apps(application_type="User")
    return {
        bundle: dict(name=info.get("CFBundleDisplayName") or info.get("CFBundleName"),
                     version=info.get("CFBundleShortVersionString"))
        for bundle, info in apps.items()
    }


async def mounted(rsd):
    async with opened(PersonalizedImageMounter(lockdown=rsd)) as mounter:
        async with asyncio.timeout(10):
            return await mounter.is_image_mounted(PersonalizedImageMounter.IMAGE_TYPE)


async def ensure_ddi(rsd, allow_mount):
    if await mounted(rsd):
        return "present"
    if not allow_mount:
        raise PrerequisiteError("DDI 未挂载，请先用 Xcode 准备设备或显式使用 --mount-ddi")
    # iOS 27 Cryptex installation needs RSD, not the USB lockdown client.
    try:
        async with asyncio.timeout(180):
            await auto_mount(rsd, replace=False)
    except AlreadyMountedError:  # Xcode may have finished while we were checking.
        pass
    if not await mounted(rsd):
        raise PrerequisiteError("DDI 挂载后复查仍不可用")
    return "mounted"


@asynccontextmanager
async def session(udid, bundle, allow_mount, emit):
    emit("stage", name="USB/lockdown")
    async with lockdown(udid) as client:
        try:
            version = Version(client.product_version)
        except (InvalidVersion, TypeError) as exc:
            raise PrerequisiteError("无法识别 ProductVersion") from exc
        if version.major != 27:
            raise PrerequisiteError(f"此验证工具限定 iOS 27，当前版本 {version}")
        emit("stage", name="apps", ios=str(version))
        apps = await installed(client)
        if bundle not in apps:
            raise PrerequisiteError("用户 App 列表中没有该 bundle ID，请用 apps 核对")
        emit("stage", name="developer_mode", bundle=bundle, app=apps[bundle])
        async with asyncio.timeout(10):
            if not await client.get_developer_mode_status():
                raise PrerequisiteError("请先在设备上打开开发者模式")
    emit("stage", name="tunnel/RSD")
    async with opened(PreferredRsdTunnel(serial=udid, autopair=False), 25) as rsd:
        if rsd.udid.replace("-", "") != udid.replace("-", "") or Version(rsd.product_version) != version:
            raise PrerequisiteError("RSD 设备标识或版本与 USB 不匹配")
        select_usb(await usb_devices(), udid)
        emit("stage", name="DDI", rsd_version=rsd.product_version)
        ddi = await ensure_ddi(rsd, allow_mount)
        emit("stage", name="DVT", ddi=ddi)
        async with opened(DvtProvider(rsd)) as dvt:
            yield dvt
