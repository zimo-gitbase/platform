"""导出 NestJS 侧可导入的夹具 JSON（跨库同步，不做运行时耦合）。

Django 与 NestJS 各用独立数据库（SQLite/MySQL vs PostgreSQL），因此不直连对方库，
而是由本命令把「Nest 侧缺失/需要同步的事实」导出成一份 JSON，再用
`api/scripts/import-fixtures.js` 以 Prisma upsert 幂等导入。

导出内容（顶层恰好六个键）：
    projects:      [{id, key, name}]                        # id 仅作对照，导入按 key 匹配
    knowledge:     [{projectId, sections, sources, status, version}]
    testcases:     [{projectId, code, tags}]
    defects:       [{projectId, code, source, severity, status}]
    testLevelRuns: [{projectId, level, source, total, passed, failed, skipped, durationMs, createdAt}]
    caseReviews:   [{projectId, caseCode, action, note, reviewer, createdAt}]

不导出凭据：
- `Project.db_url` 根本不导出；
- `ProjectKnowledge.sources.db_path` 在 Django 侧已是 EncryptedTextField 密文，原样搬运，
  本命令不做解密（Nest 侧也不需要明文；它只做展示/回查，重建知识库仍在 Django 侧）。
"""

import json
import os

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone


def _iso(value):
    return value.isoformat() if value else None


class Command(BaseCommand):
    help = "导出项目知识库/用例标签/缺陷来源/测试级别/用例评审，供 NestJS（Prisma）导入"

    def add_arguments(self, parser):
        parser.add_argument("--out", required=True, help="输出 JSON 路径，如 /tmp/nest-fixtures.json")
        parser.add_argument("--project", default="", help="只导出指定项目 key（默认全部）")
        parser.add_argument("--indent", type=int, default=2, help="JSON 缩进（默认 2）")

    def handle(self, *args, **options):
        from apps.defects.models import Defect
        from apps.executions.models import TestLevelRun
        from apps.projects.models import Project, ProjectKnowledge
        from apps.testcases.models import CaseReview, TestCase

        qs = Project.objects.all().order_by("id")
        project_key = (options.get("project") or "").strip()
        if project_key:
            qs = qs.filter(key=project_key)
            if not qs.exists():
                raise CommandError(f"项目不存在：{project_key}")
        projects = list(qs)
        if not projects:
            raise CommandError("没有可导出的项目（请先创建项目）")

        payload = {
            "projects": [{"id": p.id, "key": p.key, "name": p.name} for p in projects],
            "knowledge": self._knowledge(projects, ProjectKnowledge),
            "testcases": [
                {"projectId": row["project_id"], "code": row["code"], "tags": row["tags"] or []}
                for row in TestCase.objects.filter(project__in=projects)
                .order_by("id").values("project_id", "code", "tags")
            ],
            "defects": [
                {"projectId": row["project_id"], "code": row["code"], "source": row["source"],
                 "severity": row["severity"], "status": row["status"]}
                for row in Defect.objects.filter(project__in=projects)
                .order_by("id").values("project_id", "code", "source", "severity", "status")
            ],
            "testLevelRuns": [
                {"projectId": r.project_id, "level": r.level, "source": r.source,
                 "total": r.total, "passed": r.passed, "failed": r.failed,
                 "skipped": r.skipped, "durationMs": r.duration_ms,
                 "createdAt": _iso(r.created_at)}
                for r in TestLevelRun.objects.filter(project__in=projects).order_by("id")
            ],
            "caseReviews": [
                {"projectId": r.case.project_id, "caseCode": r.case.code, "action": r.action,
                 "note": r.note or "", "reviewer": r.reviewer.username if r.reviewer else None,
                 "createdAt": _iso(r.created_at)}
                for r in CaseReview.objects.filter(case__project__in=projects)
                .select_related("case", "reviewer").order_by("id")
            ],
        }

        out = os.path.abspath(os.path.expanduser(options["out"]))
        parent = os.path.dirname(out)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = f"{out}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=options["indent"], default=str)
            fh.write("\n")
        os.replace(tmp, out)

        self.stdout.write(
            f"已导出到 {out}：projects={len(payload['projects'])} knowledge={len(payload['knowledge'])} "
            f"testcases={len(payload['testcases'])} defects={len(payload['defects'])} "
            f"testLevelRuns={len(payload['testLevelRuns'])} caseReviews={len(payload['caseReviews'])}"
        )

    def _knowledge(self, projects, ProjectKnowledge):
        """每个项目只导出最新一份快照（Django 侧版本化，Nest 侧 projectId unique）。"""
        rows = []
        for project in projects:
            snap = (ProjectKnowledge.objects.filter(project=project)
                    .order_by("-version").first())
            if snap is None:
                continue
            rows.append({
                "projectId": project.id,
                "sections": snap.sections or {},
                "sources": snap.sources or {},
                "status": snap.status,
                "version": snap.version,
            })
        return rows
