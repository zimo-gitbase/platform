"""测试报告聚合：执行统计、通过率、缺陷分布、覆盖率、最近结果。"""
from __future__ import annotations

import os
from collections import Counter

from django.core.cache import cache

from apps.executions.models import ExecutionResult
from apps.executions.flaky import compute_flaky
from apps.projects.standards import data_version, _wire_cache_invalidation
from apps.traceability.services import build_matrix

REPORT_CACHE_PREFIX = "exec-report:"


def _cache_ttl() -> int:
    try:
        return max(0, int(os.environ.get("PLATFORM_REPORT_CACHE_TTL", "60")))
    except (TypeError, ValueError):
        return 60


def build_project_report(project, use_cache: bool = True) -> dict:
    """项目报告：默认 60s 缓存；数据写入由 standards 的信号版本号立即失效。"""
    _wire_cache_invalidation()
    ttl = _cache_ttl()
    stamp = project.updated_at.isoformat() if getattr(project, "updated_at", None) else ""
    key = f"{REPORT_CACHE_PREFIX}{project.pk}:{data_version()}:{stamp}" if (use_cache and ttl > 0) else ""
    if key:
        cached = cache.get(key)
        if cached is not None:
            return cached
    report = _build_project_report(project)
    if key:
        cache.set(key, report, ttl)
    return report


def _build_project_report(project) -> dict:
    from django.db.models import Count, F, Q
    from apps.traceability.models import CaseDefectLink
    results = (ExecutionResult.objects.filter(run__plan__project=project)
               .select_related("testcase", "run").order_by("-created_at", "-pk"))
    stats = results.aggregate(
        total=Count("id"),
        passed=Count("id", filter=Q(status="passed")),
        failed=Count("id", filter=Q(status="failed")),
        skipped=Count("id", filter=Q(status="skipped")))
    total, passed, failed = stats["total"], stats["passed"], stats["failed"]
    defect_rows = list(project.defects.values("severity", "status"))
    defects_by_status = dict(Counter(r["status"] for r in defect_rows))
    matrix = build_matrix(project)
    review_stats = project.behavior_reviews.aggregate(
        total=Count("id"), pending=Count("id", filter=Q(published_at__isnull=True)),
        superseded=Count("id", filter=Q(published_at__isnull=False) & (
            Q(requirement_version__isnull=True) |
            ~Q(requirement_version__version_no=F("requirement_version__requirement__current_version")))))
    latest = list(results[:20])
    bugs = {link.execution_result_id: {"id": link.defect_id, "code": link.defect.code}
            for link in CaseDefectLink.objects.filter(defect__project=project,
                                                       execution_result_id__in=[r.id for r in latest]).select_related("defect")}
    study = project.flow_studies.filter(adapter="orders").order_by("-pk").first()
    lab = None
    if study:
        from apps.flow_lab.services import experiment_data
        latest_experiment = experiment_data(study.campaigns.order_by("-pk").first())
        lab = {"id":study.pk, "plan_id":study.plan_id, "scenarios":len(study.traces),
               "experiment":{k:v for k,v in latest_experiment.items() if k!="results"} if latest_experiment else None}
    recent = [{
        "result_id": r.id, "testcase_id": r.testcase_id, "testcase_code": r.testcase.code, "testcase_title": r.testcase.title,
        "testcase_version": r.testcase_version, "code_version": r.code_version,
        "status": r.status, "requirement_refs": r.requirement_refs,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "defect": bugs.get(r.id), "plan_id": r.run.plan_id,
        "reason": (r.attribution or {}).get("reason") or (
            (r.evidence or {}).get("output", "")[:250] if r.status == "skipped" else ""),
    } for r in latest]
    return {
        "project": {"id": project.id, "key": project.key, "name": project.name},
        "reviews": review_stats, "flow_study":lab,
        "counts": {
            "requirements": project.requirements.count(),
            "testcases": project.testcases.count(),
            "defects": len(defect_rows),
            "executions": total,
        },
        "executions": {
            "total": total, "passed": passed, "failed": failed, "skipped": stats["skipped"],
            "pass_rate": (passed / total) if total else 0.0,
        },
        "defects_by_status": defects_by_status,
        "coverage": matrix["coverage"],
        "orphan_defects": matrix["orphan_defects"],
        "recent_results": recent,
        "trends": build_trends(project),
        "flaky_cases": compute_flaky(project),
    }

def build_trends(project, days: int = 14) -> dict:
    """近 N 天趋势：每天执行数/通过率/新建缺陷数（报告页画图用）。"""
    from datetime import timedelta
    from django.utils import timezone
    from apps.defects.models import Defect
    from django.db.models import Count, Q
    today = timezone.localdate()
    start = today - timedelta(days=days - 1)
    by_day = {r["created_at__date"]: r for r in (
        ExecutionResult.objects.filter(run__plan__project=project, created_at__date__gte=start)
        .values("created_at__date").annotate(
            total=Count("id"),
            passed=Count("id", filter=Q(status="passed")),
            failed=Count("id", filter=Q(status="failed"))))}
    defect_by_day = {r["created_at__date"]: r["n"] for r in (
        Defect.objects.filter(project=project, created_at__date__gte=start)
        .values("created_at__date").annotate(n=Count("id")))}
    rows = []
    for offset in range(days - 1, -1, -1):
        day = today - timedelta(days=offset)
        item = by_day.get(day, {})
        total, passed = item.get("total", 0), item.get("passed", 0)
        rows.append({
            "date": day.isoformat(), "total": total, "passed": passed,
            "failed": item.get("failed", 0),
            "pass_rate": round(passed / total, 4) if total else None,
            "defects_created": defect_by_day.get(day, 0),
        })
    return {"days": rows}
