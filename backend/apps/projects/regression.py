"""回归选择：变更 → 影响 → 该跑哪些用例（可解释）。"""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

PRIORITY_RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


def pick(project, *, since_days: int = 14, requirement_ids: list[int] | None = None,
         limit: int = 40) -> dict:
    from apps.requirements_mgmt.models import Requirement
    from apps.testcases.models import TestCase
    from apps.traceability.models import RequirementCaseLink
    from apps.executions.flaky import compute_flaky

    since = timezone.now() - timedelta(days=max(1, since_days))
    req_qs = Requirement.objects.filter(project=project)
    if requirement_ids:
        req_qs = req_qs.filter(id__in=requirement_ids)
    changed = list(req_qs.filter(updated_at__gte=since))
    changed_ids = {r.id for r in changed}

    picked: dict[int, dict] = {}

    def add(case, reason, weight):
        row = picked.setdefault(case.id, {"id": case.id, "code": case.code, "title": case.title,
                                          "priority": case.priority, "reasons": [], "weight": 0})
        if reason not in row["reasons"]:
            row["reasons"].append(reason)
        row["weight"] = max(row["weight"], weight)

    links = RequirementCaseLink.objects.filter(requirement__project=project).select_related("testcase")
    for link in links:
        if link.requirement_id in changed_ids:
            add(link.testcase, f"需求 {link.requirement.code} 近 {since_days} 天变更", 100)
    for case in TestCase.objects.filter(project=project, priority="P0", status="active"):
        add(case, "P0 核心用例", 60)
    for case in TestCase.objects.filter(project=project, code_artifacts__status="stale").distinct():
        add(case, "代码产物已过期（需重生成/确认）", 80)
    try:
        for e in compute_flaky(project)[:10]:
            case = TestCase.objects.filter(project=project, id=e["testcase_id"]).first()
            if case:
                add(case, f"不稳定用例（翻转率 {e.get('flip_rate')}）", 70)
    except Exception:
        pass

    rows = sorted(picked.values(), key=lambda x: (-x["weight"], PRIORITY_RANK.get(x["priority"], 9), x["code"]))
    return {"since_days": since_days, "changed_requirements": [r.code for r in changed],
            "total_candidates": len(rows),
            "cases": rows[:limit]}
