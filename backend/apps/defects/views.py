from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from apps.core.api import ok, fail, parse_body, current_operator
from apps.traceability.services import trace_for_defect
from .models import Defect, DefectVersion, AssignmentHistory

def defect_detail(request, defect_id: int):
    defect = get_object_or_404(Defect, id=defect_id)
    data = trace_for_defect(defect)
    from .suggestions import build_fix_suggestion
    data["fix_suggestion"] = build_fix_suggestion(defect)
    return ok(data)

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
    return ok({"id": defect.id, "status": defect.status, "version": defect.current_version})


def list_project_defects(request, project_id: int):
    from apps.projects.models import Project
    project = get_object_or_404(Project, id=project_id)
    rows = [{"id": d.id, "code": d.code, "title": d.title, "status": d.status,
             "severity": d.severity, "assignee_id": d.assignee_id}
            for d in project.defects.all().order_by("code")]
    return ok({"defects": rows})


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
        return ok({"submitted": True, "external_id": defect.external_id})
    except rq.RequestException as exc:
        return fail(f"外部缺陷系统提交失败：{exc}", status=502)
