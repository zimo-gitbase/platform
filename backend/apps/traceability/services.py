"""追溯查询与影响分析：需求 <-> 用例 <-> BUG 三向可达。"""
from __future__ import annotations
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
    versions = [{"version_no": v.version_no, "content": v.content, "source": v.source,
                 "change_note": v.change_note} for v in req.versions.all()]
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
    return {"id": case.id, "project_id": case.project_id, "code": case.code, "title": case.title, "kind": case.kind,
            "status": case.status, "current_version": case.current_version,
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
    return {"id": defect.id, "project_id": defect.project_id, "code": defect.code, "title": defect.title, "status": defect.status,
            "severity": defect.severity, "assignee_id": defect.assignee_id,
            "reporter_id": defect.reporter_id, "current_version": defect.current_version,
            "requirements": reqs, "testcases": cases}

def build_matrix(project) -> dict:
    rows = []
    for req in project.requirements.all().order_by("code"):
        trace = trace_for_requirement(req)
        rows.append({"requirement": {"id": req.id, "code": req.code, "title": req.title,
                                     "version": req.current_version},
                     "testcase_count": len(trace["testcases"]),
                     "defect_count": len(trace["defects"]),
                     "testcases": trace["testcases"], "defects": trace["defects"],
                     "covered": len(trace["testcases"]) > 0})
    orphan_defects = []
    for defect in project.defects.all():
        if not defect.requirement_links.exists():
            orphan_defects.append({"id": defect.id, "code": defect.code, "title": defect.title})
    total = len(rows)
    covered = sum(1 for r in rows if r["covered"])
    return {"rows": rows, "orphan_defects": orphan_defects,
            "coverage": {"requirements": total, "covered": covered,
                         "rate": (covered / total) if total else 0.0}}
