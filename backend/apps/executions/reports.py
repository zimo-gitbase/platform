"""测试报告聚合：执行统计、通过率、缺陷分布、覆盖率、最近结果。"""
from __future__ import annotations
from collections import Counter
from apps.executions.models import ExecutionResult
from apps.executions.flaky import compute_flaky
from apps.traceability.services import build_matrix

def build_project_report(project) -> dict:
    results = (ExecutionResult.objects.filter(run__plan__project=project)
               .select_related("testcase").order_by("-created_at"))
    total = results.count()
    passed = results.filter(status="passed").count()
    failed = results.filter(status="failed").count()
    defects = project.defects.all()
    matrix = build_matrix(project)
    recent = [{
        "result_id": r.id, "testcase_code": r.testcase.code, "testcase_title": r.testcase.title,
        "testcase_version": r.testcase_version, "code_version": r.code_version,
        "status": r.status, "requirement_refs": r.requirement_refs,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    } for r in results[:20]]
    return {
        "project": {"id": project.id, "key": project.key, "name": project.name},
        "counts": {
            "requirements": project.requirements.count(),
            "testcases": project.testcases.count(),
            "defects": defects.count(),
            "executions": total,
        },
        "executions": {
            "total": total, "passed": passed, "failed": failed,
            "pass_rate": (passed / total) if total else 0.0,
        },
        "defects_by_status": dict(Counter(d.status for d in defects)),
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
    today = timezone.localdate()
    rows = []
    for offset in range(days - 1, -1, -1):
        day = today - timedelta(days=offset)
        day_results = ExecutionResult.objects.filter(
            run__plan__project=project, created_at__date=day)
        total = day_results.count()
        passed = day_results.filter(status="passed").count()
        rows.append({
            "date": day.isoformat(), "total": total, "passed": passed,
            "failed": day_results.filter(status="failed").count(),
            "pass_rate": round(passed / total, 4) if total else None,
            "defects_created": Defect.objects.filter(project=project, created_at__date=day).count(),
        })
    return {"days": rows}
