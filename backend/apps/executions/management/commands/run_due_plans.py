"""定时回归入口：python manage.py run_due_plans（由 start-scheduler.sh 每分钟调用）。"""
from django.core.management.base import BaseCommand
from apps.executions.plans import run_due_plans

class Command(BaseCommand):
    help = "执行所有到期的定时测试计划"

    def handle(self, *args, **options):
        ran = run_due_plans()
        for item in ran:
            self.stdout.write(f"plan {item['plan_id']} -> run {item['run_id']} ({item['total']} cases)")
        self.stdout.write(f"done: {len(ran)} plan(s)")
