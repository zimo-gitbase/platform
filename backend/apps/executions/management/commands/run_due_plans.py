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
        import os
        import socket
        from apps.executions.locks import acquire, release
        holder = f"{socket.gethostname()}:{os.getpid()}"
        if not acquire("scheduler", holder, ttl=600):
            self.stdout.write("另一个调度实例持有锁，本轮跳过")
            return
        try:
            return self._run_all(*args, **options)
        finally:
            release("scheduler", holder)

    def _run_all(self, *args, **options):
        from apps.executions.plans import detect_missed_runs
        ran = []
        missed = []
        error = ""
        try:
            missed = detect_missed_runs()
            ran = run_due_plans()
        except Exception as exc:  # noqa: BLE001 — 异常摘要进心跳，调度循环继续
            error = str(exc)[:500]
            self.stderr.write(f"run_due_plans 异常：{error}")
        hb, _ = SchedulerHeartbeat.objects.get_or_create(id=1)
        hb.last_check_at = timezone.now()
        hb.last_run_count = len(ran)
        hb.missed_run_count = (hb.missed_run_count or 0) + len(missed)
        hb.last_error = error
        hb.save()
        gate_results = []
        try:
            from apps.projects.gatesched import run_due_gates
            gate_results = run_due_gates()
        except Exception as exc:  # noqa: BLE001
            self.stderr.write(f"run_due_gates 异常：{str(exc)[:300]}")
        task_results = []
        try:
            from apps.executions.taskcheck import run_due_task_checks
            task_results = run_due_task_checks()
        except Exception as exc:  # noqa: BLE001
            self.stderr.write(f"task checks 异常：{str(exc)[:300]}")
        for item in ran:
            self.stdout.write(f"plan {item['plan_id']} -> run {item['run_id']} ({item['total']} cases)")
        for g in gate_results:
            self.stdout.write(f"gate {g.get('project')} -> {g.get('verdict', g.get('error', ''))}")
        for t in task_results:
            self.stdout.write(f"task {t.get('name')} -> {t.get('status')}")
        self.stdout.write(f"done: {len(ran)} plan(s), {len(gate_results)} gate(s), {len(task_results)} task check(s)")
