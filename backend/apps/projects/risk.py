"""风险排序：决定“先测什么”。依据可解释，不引入黑箱评分。"""
from __future__ import annotations

from django.utils import timezone

CRITICAL = ("支付", "权限", "越权", "同步", "删除", "登录", "绑定", "数据", "隔离", "幂等", "回滚")
RECENT_DAYS = 14


def rank(project, limit: int = 30) -> list[dict]:
    from apps.requirements_mgmt.models import Requirement
    from apps.traceability.models import RequirementCaseLink, RequirementDefectLink
    from apps.testcases.models import TestCase
    from apps.executions.models import ExecutionResult

    now = timezone.now()
    reqs = list(Requirement.objects.filter(project=project))
    case_links = {}
    for rid, cid in RequirementCaseLink.objects.filter(requirement__project=project).values_list("requirement_id", "testcase_id"):
        case_links.setdefault(rid, set()).add(cid)
    defect_counts: dict[int, int] = {}
    open_defects: dict[int, int] = {}
    from apps.defects.models import Defect
    for rid, did in RequirementDefectLink.objects.filter(requirement__project=project).values_list("requirement_id", "defect_id"):
        defect_counts[rid] = defect_counts.get(rid, 0) + 1
        d = Defect.objects.filter(id=did).only("status").first()
        if d and d.status not in ("closed", "verified"):
            open_defects[rid] = open_defects.get(rid, 0) + 1
    failed: dict[int, int] = {}
    for cid, rid in [(cid, rid) for rid, cids in case_links.items() for cid in cids]:
        n = ExecutionResult.objects.filter(testcase_id=cid, status__in=("failed", "error")).count()
        if n:
            failed[rid] = failed.get(rid, 0) + n

    rows = []
    for r in reqs:
        reasons, score = [], 0
        dc = defect_counts.get(r.id, 0)
        if dc:
            score += min(dc, 5) * 3; reasons.append(f"历史缺陷 {dc} 个")
        od = open_defects.get(r.id, 0)
        if od:
            score += min(od, 3) * 2; reasons.append(f"未关闭缺陷 {od} 个")
        if not case_links.get(r.id):
            score += 5; reasons.append("无任何用例覆盖")
        elif len(case_links[r.id]) < 2:
            score += 2; reasons.append("仅 1 条用例")
        if (r.updated_at and (now - r.updated_at).days <= RECENT_DAYS):
            score += 3; reasons.append(f"{RECENT_DAYS} 天内变更")
        hits = [w for w in CRITICAL if w in (r.title or "")]
        if hits:
            score += 2 * min(len(hits), 3); reasons.append("涉及高风险词：" + "、".join(hits))
        fn = failed.get(r.id, 0)
        if fn:
            score += min(fn, 4) * 2; reasons.append(f"历史失败 {fn} 次")
        rows.append({"requirement": {"id": r.id, "code": r.code, "title": r.title,
                                     "version": r.current_version},
                     "score": score, "reasons": reasons,
                     "cases": len(case_links.get(r.id, [])), "defects": dc})
    rows.sort(key=lambda x: (-x["score"], x["requirement"]["code"]))
    return rows[:limit]
