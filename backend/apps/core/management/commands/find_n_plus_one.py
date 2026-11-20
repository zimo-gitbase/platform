"""扫描报告构建时的 SQL 条数，定位 N+1 重复查询。

用法::

    python manage.py find_n_plus_one                       # 默认项目 1、2
    python manage.py find_n_plus_one --limit 5             # 只看前 5 条重复模式/最慢 SQL
    python manage.py find_n_plus_one --project-ids 2,7     # 指定项目

判定依据：把捕获的 SQL 抹掉字面量后聚类，同一模板重复出现（count>1）且条数随数据量线性增长，
即典型 N+1。命令只读，不写库。
"""
from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.core.querycount import audit_querysets
from apps.projects.models import Project


class Command(BaseCommand):
    help = "审计项目报告构建的 SQL 查询数，找出 N+1 重复查询"

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=10,
                            help="每个审计项展示的重复模式/最慢 SQL 条数（默认 10）")
        parser.add_argument("--project-ids", default="1,2",
                            help="要审计的项目 id，逗号分隔（默认 1,2）")

    def handle(self, *args, **options):
        raw_ids = [x.strip() for x in str(options["project_ids"]).split(",") if x.strip()]
        ids = [int(x) for x in raw_ids if x.isdigit()]
        if not ids:
            self.stdout.write(self.style.WARNING(f"项目 id 参数非法：{options['project_ids']}"))
            return
        limit = max(1, int(options["limit"]))
        projects = list(Project.objects.filter(id__in=ids).order_by("id"))
        if not projects:
            existing = list(Project.objects.order_by("id").values_list("id", "key")[:10])
            if existing:
                hint = "库里的项目：" + "、".join(f"{pid} {key}" for pid, key in existing)
            else:
                hint = "库里还没有项目，先用 POST /api/projects/ 建一个"
            self.stdout.write(self.style.WARNING(
                f"没有找到项目 {ids}：{hint}。可用 --project-ids 指定（默认 1,2）"))
            return
        missing = sorted(set(ids) - {p.id for p in projects})
        for project in projects:
            audit = audit_querysets(project, limit=limit)
            self.stdout.write("")
            self.stdout.write(self.style.MIGRATE_HEADING(
                f"项目 {project.id} {project.key}（{project.name}）"))
            for result in audit["audits"]:
                self._report_audit(result, limit)
        if missing:
            self.stdout.write("")
            self.stdout.write(self.style.WARNING(f"跳过不存在的项目 id：{missing}"))

    def _report_audit(self, result: dict, limit: int) -> None:
        total = result["total"]
        style = self.style.ERROR if total > 40 else (
            self.style.WARNING if total > 30 else self.style.SUCCESS)
        self.stdout.write(style(f"  {result['name']}：{total} 条 SQL"))
        tables = list(result["by_table"].items())[:limit]
        if tables:
            self.stdout.write("    热点表：" + "、".join(f"{t} {n}" for t, n in tables))
        repeated = [r for r in result["repeated"] if r["count"] > 2]
        if repeated:
            self.stdout.write(self.style.WARNING("    重复 SQL 模板（疑似 N+1）："))
            for row in repeated[:limit]:
                self.stdout.write(f"      {row['count']}× {row['pattern']}")
        slowest = result["slowest"][:limit]
        if slowest:
            self.stdout.write("    最慢 SQL：")
            for row in slowest:
                self.stdout.write(f"      {row['ms']}ms [{row['table']}] {row['sql'][:150]}")
