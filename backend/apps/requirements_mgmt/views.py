from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from apps.core.api import ok, fail, parse_body, current_operator, can_write_project
from apps.projects.models import Project
from apps.traceability.services import trace_for_requirement
from .models import Requirement
from . import services

@csrf_exempt
def import_document(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    operator = current_operator(request)
    if not can_write_project(operator, project):
        return fail("无项目写权限", status=403)
    data = parse_body(request)
    content = data.get("content")
    title = data.get("title", "需求文档")
    if request.FILES.get("file"):
        from .fileparse import extract_text
        upload = request.FILES["file"]
        try:
            content = extract_text(upload.name, upload.read())
        except (ValueError, RuntimeError, KeyError) as exc:
            return fail(f"文件解析失败：{exc}")
        title = request.POST.get("title") or upload.name
    if not content:
        return fail("content 必填：需求文档全文（或上传 .md/.txt/.docx/.pdf 文件）")
    created = services.import_document(project, title, content, user=operator)
    return ok({"created": [{"id": r.id, "code": r.code, "title": r.title} for r in created]}, status=201)

@csrf_exempt
def create_requirement_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    if request.method == "GET":
        rows = [{"id": r.id, "code": r.code, "title": r.title,
                 "current_version": r.current_version, "status": r.status}
                for r in project.requirements.all().order_by("code")]
        return ok({"requirements": rows})
    operator = current_operator(request)
    data = parse_body(request)
    if not data.get("title"):
        return fail("title 必填")
    req = services.create_requirement(project, data["title"], data.get("content", data["title"]),
                                      user=operator, acceptance=data.get("acceptance_criteria", ""))
    return ok({"id": req.id, "code": req.code, "version": req.current_version}, status=201)

def requirement_detail(request, req_id: int):
    req = get_object_or_404(Requirement, id=req_id)
    return ok(trace_for_requirement(req))

@csrf_exempt
def upgrade_requirement_view(request, req_id: int):
    req = get_object_or_404(Requirement, id=req_id)
    operator = current_operator(request)
    data = parse_body(request)
    if not data.get("content"):
        return fail("content 必填：新版本需求内容")
    services.upgrade_requirement(req, data["content"], user=operator, change_note=data.get("change_note", ""))
    req.refresh_from_db()
    payload = {"id": req.id, "code": req.code, "version": req.current_version}
    if data.get("auto_regen", True):
        from apps.projects.regen import regenerate_for_requirement
        payload["regen"] = regenerate_for_requirement(
            req, use_llm=bool(data.get("use_llm", False)), user=operator)
    return ok(payload)


@csrf_exempt
def regenerate_cases_view(request, req_id: int):
    """手动触发：按需求当前版本与上一版差异，再生关联用例。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    req = get_object_or_404(Requirement, id=req_id)
    data = parse_body(request)
    from apps.projects.regen import regenerate_for_requirement
    out = regenerate_for_requirement(req, use_llm=bool(data.get("use_llm", True)),
                                     user=current_operator(request))
    return ok(out)


@csrf_exempt
def generate_cases_view(request, req_id: int):
    """按需求一键智能生成用例（正向/异常/权限/边界），自动挂钩本需求当前版本。"""
    req = get_object_or_404(Requirement, id=req_id)
    data = parse_body(request)
    from .casegen import generate_cases_for_requirement
    created = generate_cases_for_requirement(req, user=current_operator(request),
                                             kinds=data.get("kinds"))
    return ok({"created": [{"id": c.id, "code": c.code, "title": c.title} for c in created]}, status=201)
