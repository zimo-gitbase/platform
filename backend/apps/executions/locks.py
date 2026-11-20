"""调度器分布式锁：DB 行锁 + 过期时间，多实例只允许一个跑计划。"""
from __future__ import annotations

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone


def acquire(name: str, holder: str, ttl: int = 600) -> bool:
    now = timezone.now()
    with transaction.atomic():
        lock = SchedulerLock.objects.select_for_update().filter(name=name).first()
        if lock is None:
            try:
                SchedulerLock.objects.create(name=name, holder=holder,
                                             expires_at=now + timedelta(seconds=ttl))
                return True
            except IntegrityError:
                lock = SchedulerLock.objects.select_for_update().get(name=name)
        if lock.expires_at and lock.expires_at > now and lock.holder != holder:
            return False
        lock.holder = holder
        lock.expires_at = now + timedelta(seconds=ttl)
        lock.save(update_fields=["holder", "expires_at", "updated_at"])
        return True


def release(name: str, holder: str) -> bool:
    return bool(SchedulerLock.objects.filter(name=name, holder=holder).update(
        holder="", expires_at=None, updated_at=timezone.now()))


from .models import SchedulerLock  # noqa: E402  (避免循环导入)
