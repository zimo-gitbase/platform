from datetime import timedelta

from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from apps.core.api import ok, fail, parse_body, current_operator
from apps.core.pagination import paginate
from apps.core.audit import log_audit
from apps.traceability.services import trace_for_defect
from .models import Defect, DefectVersion, AssignmentHistory
from .suggestions import build_fix_suggestion, build_rule_suggestion

FIX_SUGGESTION_TTL = timedelta(hours=24)


def defect_detail(request, defect_id: int):
    """详情默认不调 LLM：24 小时内的大模型缓存直接返回，否则返回规则版建议（毫秒级）。"""
    defect = get_object_or_404(Defect, id=defect_id)
    data = trace_for_defect(defect)
    cached = defect.fix_suggestion
    fresh = (isinstance(cached, dict) and cached
             and defect.fix_suggestion_at
             and (timezone.now() - defect.fix_suggestion_at) <= FIX_SUGGESTION_TTL)
    data["ai_triage"] = defect.ai_triage or {}
    data["ai_triage_at"] = defect.ai_triage_at.isoformat() if defect.ai_triage_at else None
    if fresh:
        data["fix_suggestion"] = cached
        data["fix_suggestion_source"] = "cache"
        data["fix_suggestion_pending"] = cached.get("source") != "llm"
    else:
        data["fix_suggestion"] = build_rule_suggestion(defect)
        data["fix_suggestion_source"] = "rule"
        data["fix_suggestion_pending"] = True
    return ok(data)


@csrf_exempt
def refresh_fix_suggestion_view(request, defect_id: int):
    """POST：用大模型重新分析修复建议并写入缓存；LLM 不可用时返回规则版并注明。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    defect = get_object_or_404(Defect, id=defect_id)
    from apps.core import llm
    suggestion = build_fix_suggestion(defect)
    llm_used = "大模型分析" in suggestion.get("summary", "")
    suggestion = dict(suggestion)
    suggestion["source"] = "llm" if llm_used else "rule"
    defect.fix_suggestion = suggestion
    defect.fix_suggestion_at = timezone.now()
    defect.save(update_fields=["fix_suggestion", "fix_suggestion_at", "updated_at"])
    log_audit(current_operator(request), "defect.fix_suggestion_refresh", "defect", defect.id,
              {"project_id": defect.project_id, "source": suggestion["source"]})
    return ok({"fix_suggestion": suggestion,
               "fix_suggestion_source": suggestion["source"],
               "llm_available": bool(llm.configured())})


@csrf_exempt
def assign_defect_view(request, defect_id: int):
    defect = get_object_or_404(Defect, id=defect_id)
    data = parse_body(request)
    username = data.get("assignee")
    if not username:
        return fail("assignee 必填：目标成员用户名")
    target, _ = get_user_model().objects.get_or_create(username=username)
    AssignmentHistory.objects.create(defect=defect, from_user=defect.assignee,
                                     to_user=target, changed_by=current_operator(request))
    defect.assignee = target
    if defect.status == "new":
        defect.status = "assigned"
    defect.save(update_fields=["assignee", "status", "updated_at"])
    log_audit(current_operator(request), "defect.assign", "defect", defect.id,
              {"project_id": defect.project_id, "assignee": target.username})
    return ok({"id": defect.id, "assignee": target.username, "status": defect.status})


@csrf_exempt
def change_status_view(request, defect_id: int):
    defect = get_object_or_404(Defect, id=defect_id)
    data = parse_body(request)
    new_status = data.get("status")
    valid = dict(Defect._meta.get_field("status").choices)
    if new_status not in valid:
        return fail(f"status 非法，可选：{list(valid)}")
    operator = current_operator(request)
    new_no = defect.current_version + 1
    DefectVersion.objects.create(defect=defect, version_no=new_no,
                                 description=data.get("note", f"状态变更为 {new_status}"),
                                 status_snapshot=new_status,
                                 change_note=data.get("note", ""), created_by=operator)
    defect.status = new_status
    defect.current_version = new_no
    defect.save(update_fields=["status", "current_version", "updated_at"])
    log_audit(operator, "defect.status_change", "defect", defect.id,
              {"project_id": defect.project_id, "status": new_status, "version": new_no})
    return ok({"id": defect.id, "status": defect.status, "version": defect.current_version})


@csrf_exempt
def list_project_defects(request, project_id: int):
    from apps.projects.models import Project
    project = get_object_or_404(Project, id=project_id)
    if request.method == "POST":
        from .services import _next_code
        from apps.core.module_views import normalize_module
        data = parse_body(request)
        title = (data.get("title") or "").strip()
        if not title:
            return fail("title 必填")
        severity = str(data.get("severity") or "major").lower()
        if severity not in ("blocker", "critical", "major", "minor"):
            severity = "major"
        operator = current_operator(request)
        from apps.projects.module_catalog import node_for_path
        resolved=normalize_module(data.get("module",""))
        defect = Defect.objects.create(
            project=project,
            code=_next_code(project),
            title=title,
            module=resolved,module_node=node_for_path(project.pk,resolved),
            severity=severity,
            source="manual",
            status="new",
            reporter=operator,
            current_version=1,
        )
        steps = data.get("reproduce_steps") or []
        if isinstance(steps, str):
            steps = [line.strip() for line in steps.splitlines() if line.strip()]
        DefectVersion.objects.create(
            defect=defect,
            version_no=1,
            description=(data.get("description") or title).strip(),
            reproduce_steps=steps,
            status_snapshot="new",
            change_note="手工提交缺陷",
            created_by=operator,
        )
        log_audit(operator, "defect.create", "defect", defect.id,
                  {"project_id": project.id, "code": defect.code, "severity": severity})
        return ok({"id": defect.id, "code": defect.code, "status": defect.status}, status=201)

    # 分页：?limit=&offset=（默认 50 条），select_related 消掉关联用户/迭代的 N+1
    qs = (project.defects
          .select_related("assignee", "reporter", "iteration_found", "iteration_fixed")
          .order_by("code"))
    page = paginate(qs, request)
    rows = [{
        "id": d.id,
        "code": d.code,
        "title": d.title,
        "module": d.module or "", "module_id": d.module_node_id,
        "status": d.status,
        "severity": d.severity,
        "source": d.source,
        "current_version": d.current_version,
        "assignee_id": d.assignee_id,
        "assignee": d.assignee.username if d.assignee else "",
        "reporter": d.reporter.username if d.reporter else "",
        "iteration_found": d.iteration_found.name if d.iteration_found else "",
        "external_system": d.external_system or "",
        "external_id": d.external_id or "",
        "has_ai_triage": bool(d.ai_triage),
        "updated_at": d.updated_at.isoformat() if d.updated_at else "",
    } for d in page["rows"]]
    return ok({"defects": rows, "total": page["total"], "limit": page["limit"],
               "offset": page["offset"], "has_more": page["has_more"]})


@csrf_exempt
def submit_external_view(request, defect_id: int):
    """提交到外部缺陷系统 {{bug_system_api}}：通过环境变量配置
    BUG_SYSTEM_API_URL 与 BUG_SYSTEM_API_TOKEN 后启用；未配置时明确返回未配置，不假装提交成功。
    按 Steven 决策：提交免审批。"""
    import os
    import requests as rq
    defect = get_object_or_404(Defect, id=defect_id)
    url = os.environ.get("BUG_SYSTEM_API_URL", "")
    if not url:
        return fail("未配置外部缺陷系统：请设置环境变量 BUG_SYSTEM_API_URL（及 BUG_SYSTEM_API_TOKEN），当前 BUG 仅保存在平台内", status=409)
    payload = {"title": defect.title, "code": defect.code, "severity": defect.severity,
               "status": defect.status, "description": ""}
    version = defect.versions.order_by("-version_no").first()
    if version:
        payload["description"] = version.description
    try:
        resp = rq.post(url, json=payload, timeout=15,
                       headers={"Authorization": f"Bearer {os.environ.get('BUG_SYSTEM_API_TOKEN', '')}"})
        resp.raise_for_status()
        body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        defect.external_system = "bug_system_api"
        defect.external_id = str(body.get("id", ""))
        defect.save(update_fields=["external_system", "external_id", "updated_at"])
        log_audit(current_operator(request), "defect.submit_external", "defect", defect.id,
                  {"project_id": defect.project_id, "external_id": defect.external_id})
        return ok({"submitted": True, "external_id": defect.external_id})
    except rq.RequestException as exc:
        return fail(f"外部缺陷系统提交失败：{exc}", status=502)
