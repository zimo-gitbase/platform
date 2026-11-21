"""Appium 设备池：注册 / 租用 / 释放 / 心跳 / 健康检查。

规则（与执行证据口径一致，任何一步失败都不伪造设备可用）：
- 可租用 = status=idle，或 status=busy 但租约已过期（lease_until <= now，进程崩溃不会永久占死）；
  offline 设备必须经健康检查恢复后才回到池子。
- 租用在一个事务里 select_for_update 取行，置 busy + lease_until = now + 600s，避免并发重复分配；
  优先本项目的设备，其次全局设备（project 为空）。
- 释放：ok=True 回 idle，ok=False 置 offline（设备类失败/不可达），同时刷新 last_seen。
- 健康检查只问 Appium /status（AppiumDriver().available），不跑用例、不写执行结果。
"""
from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import AppiumDevice

LEASE_SECONDS = 600


def _locked(qs):
    """SQLite 不支持 SELECT ... FOR UPDATE（看起来像锁，实际没有），退回普通查询；
    MySQL/SQLite 之外的正式部署仍是行锁，事务内的读-改-写不会并发重复分配。"""
    from django.db import connection
    if connection.features.has_select_for_update:
        return qs.select_for_update()
    return qs


def register(project, name, appium_url, platform, capabilities=None, created_by=None) -> AppiumDevice:
    """注册（或更新）一台设备。同 (appium_url, name) 视为同一台，重复注册只更新元数据，
    不改 status/lease_until——不会把正在跑用例的设备抢回来。"""
    name = str(name or "").strip()
    appium_url = str(appium_url or "").strip().rstrip("/")
    platform = str(platform or "").strip().lower()
    if not name:
        raise ValueError("name 必填（设备名，同一 Appium 下唯一）")
    if not appium_url.startswith(("http://", "https://")):
        raise ValueError("appium_url 必填，且必须以 http:// 或 https:// 开头")
    if platform not in {"android", "ios", "windows", "macos"}:
        raise ValueError("platform 只支持 android / ios / windows / macos")
    caps = capabilities if isinstance(capabilities, dict) else {}

    device, created = AppiumDevice.objects.get_or_create(
        appium_url=appium_url, name=name,
        defaults={"project": project, "platform": platform, "capabilities": caps,
                  "status": "idle", "created_by": created_by})
    if not created:
        device.project = project
        device.platform = platform
        device.capabilities = caps
        device.save(update_fields=["project", "platform", "capabilities", "updated_at"])
    return device


def lease(project, platform, seconds: int = LEASE_SECONDS) -> AppiumDevice | None:
    """租一台设备：没有可用设备返回 None（调用方据此回 409，不伪造执行）。"""
    platform = str(platform or "").strip().lower()
    if not platform:
        return None
    now = timezone.now()
    free = Q(status="idle") | (Q(status="busy") & Q(lease_until__lte=now))
    scopes = [Q(project=project), Q(project__isnull=True)] if project is not None else [Q(project__isnull=True)]
    with transaction.atomic():
        picked = None
        for scope in scopes:  # 项目私有优先，其次全局设备
            picked = (_locked(AppiumDevice.objects.filter(free & scope, platform__iexact=platform))
                      .order_by("id").first())
            if picked is not None:
                break
        if picked is None:
            return None
        picked.status = "busy"
        picked.lease_until = now + timedelta(seconds=int(seconds or LEASE_SECONDS))
        picked.save(update_fields=["status", "lease_until", "updated_at"])
        return picked


def heartbeat(device: AppiumDevice | None) -> AppiumDevice | None:
    """刷新 last_seen；不做状态变更（状态由释放/健康检查决定）。"""
    if device is None:
        return None
    device.last_seen = timezone.now()
    device.save(update_fields=["last_seen", "updated_at"])
    return device


def release(device: AppiumDevice | None, ok: bool = True) -> AppiumDevice | None:
    """交还设备：ok=True 回空闲池，ok=False 置 offline（等健康检查确认后再回池）。"""
    if device is None:
        return None
    device.status = "idle" if ok else "offline"
    device.lease_until = None
    device.save(update_fields=["status", "lease_until", "updated_at"])
    return heartbeat(device)


def health(device: AppiumDevice | None) -> tuple[bool, str]:
    """健康检查：只问 Appium /status；可用则顺带刷新 last_seen。"""
    if device is None:
        return False, "设备不存在"
    from .appium import AppiumDriver
    available, reason = AppiumDriver().available({"appium_url": device.appium_url})
    if available:
        heartbeat(device)
    return available, reason


def list_for_project(project):
    """项目可见设备：本项目私有设备 + 全局设备。"""
    scope = Q(project__isnull=True)
    if project is not None:
        scope |= Q(project=project)
    return AppiumDevice.objects.filter(scope).order_by("id")


def device_dict(device: AppiumDevice | None) -> dict:
    if device is None:
        return {}
    return {
        "id": device.id,
        "project_id": device.project_id,
        "name": device.name,
        "appium_url": device.appium_url,
        "platform": device.platform,
        "capabilities": device.capabilities or {},
        "status": device.status,
        "leased": bool(device.status == "busy" and device.lease_until
                       and device.lease_until > timezone.now()),
        "lease_until": device.lease_until.isoformat() if device.lease_until else None,
        "last_seen": device.last_seen.isoformat() if device.last_seen else None,
        "created_at": device.created_at.isoformat() if device.created_at else None,
    }
