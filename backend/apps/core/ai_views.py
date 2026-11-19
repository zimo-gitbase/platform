"""AI 动作接口：需求→用例、缺陷分诊、覆盖计划。"""
from __future__ import annotations

from datetime import timedelta

from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from .api import ok, fail, parse_body, current_operator
from .audit import log_audit


@csrf_exempt
def ai_cases_view(request, req_id: int):
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    from apps.requirements_mgmt.models import Requirement
    from . import ai_actions
    requirement = get_object_or_404(Requirement, id=req_id)
    data = parse_body(request)
    result = ai_actions.generate_cases_for_requirement(
        requirement, create=bool(data.get("create", True)),
        limit=int(data.get("limit", 8) or 8), user=current_operator(request))
    log_audit(current_operator(request), "requirement.ai_cases", "requirement", requirement.id,
              {"project_id": requirement.project_id, "count": result["count"], "source": result["source"]})
    return ok(result, status=201)


@csrf_exempt
def ai_triage_view(request, defect_id: int):
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    from apps.defects.models import Defect
    from . import ai_actions
    defect = get_object_or_404(Defect, id=defect_id)
    data = parse_body(request)
    refresh = bool(data.get("refresh"))
    cached = defect.ai_triage or {}
    if (not refresh and cached and defect.ai_triage_at
            and (timezone.now() - defect.ai_triage_at) <= timedelta(hours=24)):
        return ok({"triage": cached, "cached": True})
    triage = ai_actions.triage_defect(defect, use_llm=bool(data.get("use_llm", True)))
    log_audit(current_operator(request), "defect.ai_triage", "defect", defect.id,
              {"project_id": defect.project_id, "severity": triage.get("severity"),
               "source": triage.get("source")})
    return ok({"triage": triage})


@csrf_exempt
def ai_coverage_plan_view(request, project_id: int):
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    from apps.projects.models import Project
    from . import ai_actions
    project = get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    result = ai_actions.coverage_plan(
        project, limit=int(data.get("limit", 10) or 10),
        create_cases=bool(data.get("create", False)), user=current_operator(request))
    log_audit(current_operator(request), "project.ai_coverage_plan", "project", project.id,
              {"project_id": project.id, "uncovered": result["uncovered"],
               "created": len(result["created"])})
    return ok(result, status=201)
