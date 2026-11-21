"""批量回填历史执行结果的失败归因。

解决问题：历史执行记录未在落库时计算 attribution，导致 attribution 基准评测可用样本为 0。
用法：
  python manage.py backfill_attribution [--project-id <id>] [--dry-run]
"""
from collections import Counter
from django.core.management.base import BaseCommand
from apps.executions.models import ExecutionResult
from apps.executions.attribution import classify


class Command(BaseCommand):
    help = "批量回填历史失败执行结果的归因（ExecutionResult.attribution）"

    def add_arguments(self, parser):
        parser.add_argument("--project-id", type=int, help="限定项目 ID")
        parser.add_argument("--dry-run", action="store_true", help="演练模式，不写库")
        parser.add_argument("--overwrite", action="store_true", help="强制覆盖已有归因")

    def handle(self, *args, **options):
        project_id = options.get("project_id")
        dry_run = options.get("dry_run", False)
        overwrite = options.get("overwrite", False)

        qs = ExecutionResult.objects.filter(status="failed")
        if project_id:
            qs = qs.filter(testcase__project_id=project_id)
        if not overwrite:
            qs = qs.filter(attribution__in=[{}, None])

        total = qs.count()
        self.stdout.write(f"待处理失败执行记录数: {total}")

        categories = Counter()
        updated_count = 0

        for res in qs:
            ev = res.evidence or {}
            output = ev.get("output") or ev.get("stdout") or ev.get("error") or ev.get("message") or ""
            # 如果 evidence 中没有文本，尝试从测试用例或结果中拼接上下文
            if not output:
                output = f"ExecutionResult #{res.id} for case {res.testcase.code} failed with status {res.status}"

            cat = classify({"output": output, "passed": False})
            cat_name = cat.get("category") or "unknown"
            categories[cat_name] += 1

            if not dry_run:
                res.attribution = cat
                res.save(update_fields=["attribution"])
            updated_count += 1

        action_desc = "演练完成（未写库）" if dry_run else "回填完成"
        self.stdout.write(self.style.SUCCESS(
            f"{action_desc}！成功处理: {updated_count} 条\n"
            f"归因分布: {dict(categories)}"
        ))
