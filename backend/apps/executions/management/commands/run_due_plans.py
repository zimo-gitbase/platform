"""定时回归入口：python manage.py run_due_plans（由 start-scheduler.sh 每分钟调用）。
每次循环跑完后更新调度器心跳（SchedulerHeartbeat 单例行 id=1），供页面判断
调度进程是否在跑；本轮异常只记进心跳 last_error，不让调度循环因此退出。"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.executions.models import SchedulerHeartbeat
from apps.executions.plans import run_due_plans


class Command(BaseCommand):
    help = "执行所有到期的定时测试计划"

    def handle(self, *args, **options):
        ran = []
        error = ""
        try:
            ran = run_due_plans()
        except Exception as exc:  # noqa: BLE001 — 异常摘要进心跳，调度循环继续
            error = str(exc)[:500]
            self.stderr.write(f"run_due_plans 异常：{error}")
        SchedulerHeartbeat.objects.update_or_create(
            id=1,
            defaults={"last_check_at": timezone.now(),
                      "last_run_count": len(ran),
                      "last_error": error},
        )
        for item in ran:
            self.stdout.write(f"plan {item['plan_id']} -> run {item['run_id']} ({item['total']} cases)")
        self.stdout.write(f"done: {len(ran)} plan(s)")
