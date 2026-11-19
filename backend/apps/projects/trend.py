"""趋势：按天聚合执行、缺陷、发布判断，用于看“质量在变好还是变坏”。"""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone


def build(project, days: int = 14) -> dict:
    from apps.executions.models import ExecutionResult
    from apps.defects.models import Defect
    from apps.projects.models import ReleaseDecision

    days = max(1, min(int(days or 14), 90))
    today = timezone.now().date()
    start = today - timedelta(days=days - 1)
    series = {start + timedelta(days=i): {"date": (start + timedelta(days=i)).isoformat(),
                                          "executions": 0, "failed": 0,
                                          "defects": 0} for i in range(days)}
    for created, status in ExecutionResult.objects.filter(
            testcase__project=project, created_at__date__gte=start).values_list("created_at", "status"):
        slot = series.get(created.date())
        if slot:
            slot["executions"] += 1
            if status in ("failed", "error"):
                slot["failed"] += 1
    for created in Defect.objects.filter(project=project, created_at__date__gte=start) \
            .values_list("created_at", flat=True):
        slot = series.get(created.date())
        if slot:
            slot["defects"] += 1
    decisions = [{"verdict": d.verdict, "at": d.created_at.isoformat()}
                 for d in ReleaseDecision.objects.filter(project=project).order_by("-id")[:10]]
    return {"days": days, "series": list(series.values()), "recent_decisions": decisions}
