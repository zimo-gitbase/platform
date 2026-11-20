"""阶段 5 闭环：评审反哺、漂移检测、发布门禁、AI 质量度量。"""
from __future__ import annotations

from django.utils import timezone


def review_case(case, action: str, note: str = "", reviewer=None):
    from apps.testcases.models import CaseReview
    mapping = {"approve": "active", "reject": "disabled", "needs_review": "needs_review"}
    if action not in mapping:
        raise ValueError("action 只支持 approve/reject/needs_review")
    case.status = mapping[action]
    case.save(update_fields=["status", "updated_at"])
    return CaseReview.objects.create(case=case, action=action, note=(note or "")[:500], reviewer=reviewer)


def drift(project) -> dict:
    """漂移：用例版本 vs 代码产物版本；需求当前版本 vs 用例挂接版本。"""
    from apps.testcases.models import TestCase
    from apps.traceability.models import RequirementCaseLink
    case_rows = []
    for case in TestCase.objects.filter(project=project).prefetch_related("code_artifacts"):
        for art in case.code_artifacts.all():
            latest = art.versions.order_by("-version_no").first()
            based = latest.based_on_testcase_version if latest else None
            if based is not None and based != case.current_version:
                case_rows.append({"case": case.code, "artifact": art.file_path,
                                  "based_on": based, "current": case.current_version,
                                  "reason": "代码基于旧用例版本"})
            elif art.status == "stale":
                case_rows.append({"case": case.code, "artifact": art.file_path,
                                  "reason": "代码产物标记过期"})
    req_rows = []
    for link in RequirementCaseLink.objects.filter(requirement__project=project).select_related("requirement", "testcase"):
        if link.requirement_version != link.requirement.current_version:
            req_rows.append({"requirement": link.requirement.code,
                             "linked_version": link.requirement_version,
                             "current": link.requirement.current_version,
                             "case": link.testcase.code,
                             "reason": "需求升版后用例仍挂旧版本"})
    return {"case_drift": case_rows, "requirement_drift": req_rows,
            "stats": {"case_drift": len(case_rows), "requirement_drift": len(req_rows)}}


def ai_quality(project) -> dict:
    from apps.testcases.models import TestCase, CaseReview
    from collections import Counter
    cases = list(TestCase.objects.filter(project=project))
    by_origin = Counter(c.origin or "unknown" for c in cases)
    approved = Counter(c.origin or "unknown" for c in cases if c.status == "active")
    reviews = Counter(r.action for r in CaseReview.objects.filter(case__project=project))
    rows = []
    for origin, total in by_origin.items():
        rows.append({"origin": origin, "total": total,
                     "approved": approved.get(origin, 0),
                     "approval_rate": round(approved.get(origin, 0) / total, 3) if total else 0})
    return {"by_origin": rows, "reviews": dict(reviews)}


def gate(project, *, min_coverage: float = 0.8) -> dict:
    """发布门禁：覆盖 + critical/major + 数据断言 + 失败率，全部可解释。"""
    from apps.projects.release import decide
    release = decide(project, persist=False)
    from apps.requirements_mgmt.models import Requirement
    from apps.traceability.models import RequirementCaseLink
    total = Requirement.objects.filter(project=project).count()
    covered = RequirementCaseLink.objects.filter(requirement__project=project) \
        .values("requirement_id").distinct().count()
    rate = round(covered / total, 4) if total else 0
    blockers = list(release["reasons"]) if release["verdict"] == "block" else []
    from apps.testcases.models import TestCase
    untested = sum(1 for c in TestCase.objects.filter(project=project)
                   if "平台未适配" in (c.tags or []))
    warnings = list(release["reasons"]) if release["verdict"] == "review" else []
    if untested:
        warnings.append(f"{untested} 条用例属于未适配平台，未执行")
    if total == 0 and min_coverage > 0:
        blockers.append("项目没有需求条目，无法计算覆盖率门禁")
    elif total and rate < min_coverage:
        blockers.append(f"需求覆盖率 {rate:.0%} 低于门禁 {min_coverage:.0%}")
    warnings = release["reasons"] if release["verdict"] == "review" else []
    passed = release["verdict"] == "go" and rate >= min_coverage and not blockers
    return {"passed": passed, "verdict": release["verdict"],
            "coverage": {"rate": rate, "min": min_coverage},
            "blockers": blockers, "warnings": warnings,
            "evidence": release["evidence"], "checked_at": timezone.now().isoformat()}
