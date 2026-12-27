"""追溯查询与影响分析：需求 <-> 用例 <-> BUG 三向可达。"""
from __future__ import annotations
import csv
import io
from .models import RequirementCaseLink, CaseDefectLink, RequirementDefectLink, ImpactAnalysis

def on_requirement_upgraded(requirement, new_version_no: int) -> ImpactAnalysis:
    affected = []
    seen_cases = set()
    for link in RequirementCaseLink.objects.filter(requirement=requirement).select_related("testcase"):
        case = link.testcase
        if case.id in seen_cases:
            continue
        seen_cases.add(case.id)
        if case.status == "active":
            case.status = "needs_review"
            case.save(update_fields=["status", "updated_at"])
        affected.append({"type": "testcase", "id": case.id, "code": case.code,
                         "action": "review_and_rerun", "assignee_id": case.maintainer_id})
        for art in case.code_artifacts.all():
            if art.status != "stale":
                art.status = "stale"
                art.save(update_fields=["status", "updated_at"])
            affected.append({"type": "code", "id": art.id, "action": "regenerate_or_confirm"})
    for dlink in RequirementDefectLink.objects.filter(requirement=requirement):
        if dlink.defect.status not in ("closed", "verified"):
            affected.append({"type": "defect", "id": dlink.defect.id, "code": dlink.defect.code,
                             "action": "check_impact_of_requirement_change"})
    return ImpactAnalysis.objects.create(
        project=requirement.project, trigger_type="requirement_upgraded",
        trigger_ref=f"{requirement.code} v{new_version_no}", affected=affected)

def trace_for_requirement(req) -> dict:
    cases, seen = [], set()
    for link in req.case_links.select_related("testcase").all():
        if link.testcase_id not in seen:
            seen.add(link.testcase_id)
            c = link.testcase
            cases.append({"id": c.id, "code": c.code, "title": c.title, "kind": c.kind,
                          "status": c.status, "version": c.current_version,
                          "linked_requirement_version": link.requirement_version})
    defects, seen_d = [], set()
    for link in req.defect_links.select_related("defect").all():
        if link.defect_id not in seen_d:
            seen_d.add(link.defect_id)
            d = link.defect
            defects.append({"id": d.id, "code": d.code, "title": d.title, "status": d.status,
                            "requirement_version": link.requirement_version})
    from apps.requirements_mgmt.models import BehaviorReview
    reviews = {}
    for point in BehaviorReview.objects.filter(requirement_version__requirement=req, project_id=req.project_id):
        reviews.setdefault(point.requirement_version_id, []).append(
            {"id": point.id, "title": point.title, "published": bool(point.published_at)})
    versions = [{"reviews": reviews.get(v.pk, []), "version_no": v.version_no, "content": v.content, "source": v.source,
                 "change_note": v.change_note, "acceptance_criteria": v.acceptance_criteria}
                for v in req.versions.order_by("-version_no")]
    return {"id": req.id, "project_id": req.project_id, "code": req.code, "title": req.title, "current_version": req.current_version,
            "status": req.status, "versions": versions, "testcases": cases, "defects": defects}

def trace_for_testcase(case) -> dict:
    reqs = []
    for link in case.requirement_links.select_related("requirement").all():
        r = link.requirement
        reqs.append({"id": r.id, "code": r.code, "title": r.title,
                     "requirement_version": link.requirement_version,
                     "testcase_version": link.testcase_version})
    defects, seen = [], set()
    for link in case.defect_links.select_related("defect").all():
        if link.defect_id not in seen:
            seen.add(link.defect_id)
            d = link.defect
            defects.append({"id": d.id, "code": d.code, "title": d.title, "status": d.status})
    codes = [{"id": a.id, "kind": a.kind, "file_path": a.file_path,
              "current_version": a.current_version, "status": a.status} for a in case.code_artifacts.all()]
    version = case.versions.order_by("-version_no").first()
    review = case.reviews.select_related("reviewer").order_by("-id").first()
    return {"id": case.id, "project_id": case.project_id, "code": case.code, "title": case.title, "kind": case.kind,
            "status": case.status, "current_version": case.current_version,
            "priority": case.priority, "tags": case.tags or [], "origin": case.origin,
            "author": case.maintainer.username if case.maintainer else "",
            "created_at": case.created_at.isoformat() if case.created_at else None,
            "preconditions": version.preconditions if version else "",
            "steps": version.steps if version else [],
            "test_data": version.test_data if version else {},
            "version_source": version.source if version else "",
            "last_review": {"action": review.action, "note": review.note,
                            "reviewer": review.reviewer.get_username() if review.reviewer else ""} if review else None,
            "requirements": reqs, "defects": defects, "code_artifacts": codes}

def trace_for_defect(defect) -> dict:
    reqs = [{"id": l.requirement.id, "code": l.requirement.code, "title": l.requirement.title,
             "requirement_version": l.requirement_version}
            for l in defect.requirement_links.select_related("requirement").all()]
    cases, seen = [], set()
    for link in defect.case_links.select_related("testcase").all():
        if link.testcase_id not in seen:
            seen.add(link.testcase_id)
            c = link.testcase
            cases.append({"id": c.id, "code": c.code, "title": c.title,
                          "testcase_version": link.testcase_version})
    failures = []
    for link in defect.case_links.filter(execution_result__isnull=False).select_related(
            "execution_result__run__plan").order_by("-execution_result_id")[:30]:
        result = link.execution_result
        failures.append({"result_id": result.pk, "testcase_version": result.testcase_version,
                         "code_version": result.code_version, "plan_id": result.run.plan_id,
                         "replayable": bool(result.run.plan.snapshot.get("cases")),
                         "flow":next(iter((result.evidence.get("flows") or {}).values()), None),
                         "output": str(result.evidence.get("output", ""))[-2500:]})
    return {"id": defect.id, "project_id": defect.project_id, "failures": failures, "code": defect.code, "title": defect.title, "status": defect.status,
            "severity": defect.severity, "assignee_id": defect.assignee_id,
            "reporter_id": defect.reporter_id, "current_version": defect.current_version,
            "requirements": reqs, "testcases": cases}

def build_matrix(project) -> dict:
    """批量版：一次查询取全部需求/用例/缺陷链接，避免按需求逐条 N+1。"""
    from collections import defaultdict

    reqs = list(project.requirements.all().order_by("code").values(
        "id", "code", "title", "current_version"))
    case_map: dict[int, list[dict]] = defaultdict(list)
    seen_case: dict[int, set[int]] = defaultdict(set)
    for link in (RequirementCaseLink.objects.filter(requirement__project=project)
                 .select_related("testcase")):
        if link.testcase_id in seen_case[link.requirement_id]:
            continue
        seen_case[link.requirement_id].add(link.testcase_id)
        c = link.testcase
        case_map[link.requirement_id].append({
            "id": c.id, "code": c.code, "title": c.title, "kind": c.kind,
            "status": c.status, "version": c.current_version,
            "linked_requirement_version": link.requirement_version})
    defect_map: dict[int, list[dict]] = defaultdict(list)
    seen_defect: dict[int, set[int]] = defaultdict(set)
    for link in (RequirementDefectLink.objects.filter(requirement__project=project)
                 .select_related("defect")):
        if link.defect_id in seen_defect[link.requirement_id]:
            continue
        seen_defect[link.requirement_id].add(link.defect_id)
        d = link.defect
        defect_map[link.requirement_id].append({
            "id": d.id, "code": d.code, "title": d.title, "status": d.status,
            "requirement_version": link.requirement_version})
    rows = []
    for req in reqs:
        cases = case_map.get(req["id"], [])
        defects = defect_map.get(req["id"], [])
        rows.append({"requirement": {"id": req["id"], "code": req["code"],
                                     "title": req["title"], "version": req["current_version"]},
                     "testcase_count": len(cases), "defect_count": len(defects),
                     "testcases": cases, "defects": defects,
                     "covered": len(cases) > 0})
    linked_defect_ids = set(RequirementDefectLink.objects.filter(
        requirement__project=project).values_list("defect_id", flat=True))
    orphan_defects = list(project.defects.exclude(id__in=linked_defect_ids)
                          .values("id", "code", "title"))
    total = len(rows)
    covered = sum(1 for r in rows if r["covered"])
    return {"rows": rows, "orphan_defects": orphan_defects,
            "coverage": {"requirements": total, "covered": covered,
                         "rate": (covered / total) if total else 0.0}}


def build_matrix_csv(project) -> str:
    """用 build_matrix 的数据产出 CSV 文本（csv 模块写，逗号/换行自动加引号转义）。"""
    matrix = build_matrix(project)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["需求编号", "需求标题", "需求版本", "用例数", "缺陷数", "是否覆盖", "用例编号", "缺陷编号"])
    for row in matrix["rows"]:
        req = row["requirement"]
        w.writerow([req["code"], req["title"], req["version"],
                    row["testcase_count"], row["defect_count"],
                    "是" if row["covered"] else "否",
                    "、".join(c["code"] for c in row["testcases"]),
                    "、".join(d["code"] for d in row["defects"])])
    w.writerow([])
    w.writerow(["孤儿缺陷（无需求关联）"])
    w.writerow(["缺陷编号", "缺陷标题"])
    for d in matrix["orphan_defects"]:
        w.writerow([d["code"], d["title"]])
    return buf.getvalue()
