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


def _current_version(req):
    return req.versions.filter(version_no=req.current_version).first()


def requirement_evidences_view(request, req_id: int):
    """获取需求当前版本的证据链列表。"""
    import os
    from .models import RequirementEvidence
    from apps.aimaster.platform_tools import _project_base_dir
    req = get_object_or_404(Requirement, id=req_id)
    base_dir = _project_base_dir(req.project)
    version = _current_version(req)
    if not version:
        return ok({"evidences": []})
    rows = [{
        "id": e.id,
        "file_path": e.file_path,
        "abs_path": e.file_path if e.file_path.startswith(("http://", "https://")) else os.path.join(base_dir, e.file_path),
        "line_number": e.line_number,
        "snippet": e.snippet,
        "confidence": e.confidence,
        "has_hash": bool(e.content_hash),
        "created_at": e.created_at.isoformat(),
    } for e in RequirementEvidence.objects.filter(requirement_version=version)]
    return ok({"evidences": rows})


def requirement_review_issues_view(request, req_id: int):
    """获取需求的复核问题列表。"""
    from .models import RequirementReviewIssue
    req = get_object_or_404(Requirement, id=req_id)
    rows = [{
        "id": i.id,
        "category": i.category,
        "category_display": i.get_category_display(),
        "description": i.description,
        "code_location": i.code_location,
        "fix_suggestion": i.fix_suggestion,
        "status": i.status,
        "status_display": i.get_status_display(),
        "created_at": i.created_at.isoformat(),
        "resolved_at": i.resolved_at.isoformat() if i.resolved_at else None,
    } for i in RequirementReviewIssue.objects.filter(requirement=req)]
    return ok({"issues": rows})


@csrf_exempt
def update_review_issue_view(request, issue_id: int):
    """更新复核问题状态（open/resolved/wontfix）。"""
    from django.utils import timezone
    from .models import RequirementReviewIssue
    issue = get_object_or_404(RequirementReviewIssue, id=issue_id)
    operator = current_operator(request)
    if not can_write_project(operator, issue.requirement.project):
        return fail("无项目写权限", status=403)
    data = parse_body(request)
    status = data.get("status")
    if status not in {"open", "resolved", "wontfix"}:
        return fail("status 必须是 open/resolved/wontfix")
    issue.status = status
    if status == "resolved":
        issue.resolved_at = timezone.now()
        issue.resolved_by = operator
    else:
        issue.resolved_at = None
        issue.resolved_by = None
    issue.save()
    return ok({"id": issue.id, "status": issue.status})


def requirement_drift_alerts_view(request, req_id: int):
    """获取需求的漂移告警列表。"""
    from .models import RequirementDriftAlert
    req = get_object_or_404(Requirement, id=req_id)
    rows = [{
        "id": a.id,
        "drift_type": a.drift_type,
        "drift_type_display": a.get_drift_type_display(),
        "description": a.description,
        "file_path": a.file_path,
        "status": a.status,
        "status_display": a.get_status_display(),
        "detected_at": a.detected_at.isoformat(),
    } for a in RequirementDriftAlert.objects.filter(requirement=req)]
    return ok({"alerts": rows})


def requirement_clarifications_view(request, req_id: int):
    """获取需求的澄清卡片列表。"""
    from .models import RequirementClarification
    req = get_object_or_404(Requirement, id=req_id)
    rows = [{
        "id": c.id,
        "question": c.question,
        "answer": c.answer,
        "status": c.status,
        "status_display": c.get_status_display(),
        "created_at": c.created_at.isoformat(),
        "answered_at": c.answered_at.isoformat() if c.answered_at else None,
    } for c in RequirementClarification.objects.filter(requirement=req)]
    return ok({"clarifications": rows})


@csrf_exempt
def answer_clarification_view(request, card_id: int):
    """回答澄清卡片：写入答案并标记已澄清。"""
    from django.utils import timezone
    from .models import RequirementClarification
    card = get_object_or_404(RequirementClarification, id=card_id)
    operator = current_operator(request)
    if not can_write_project(operator, card.requirement.project):
        return fail("无项目写权限", status=403)
    data = parse_body(request)
    answer = (data.get("answer") or "").strip()
    if not answer:
        return fail("answer 必填")
    card.answer = answer
    card.status = "answered"
    card.answered_at = timezone.now()
    card.answered_by = operator
    card.save()
    return ok({"id": card.id, "status": card.status})


@csrf_exempt
def reverse_jobs_view(request, project_id: int):
    """GET：默认地址与最近一次任务；POST：启动「从被测对象生成需求」。"""
    from . import reverse, reverse_scan
    from .models import RequirementReverseJob

    project = get_object_or_404(Project, id=project_id)
    if request.method == "GET":
        reverse.active_job(project)
        job = RequirementReverseJob.objects.filter(project=project).first()
        return ok({"defaults": reverse_scan.project_source(project), "job": reverse.serialize(job) if job else None})
    if request.method != "POST":
        return fail("仅支持 GET / POST", status=405)
    operator = current_operator(request)
    if not can_write_project(operator, project):
        return fail("无项目写权限", status=403)
    if reverse.active_job(project):
        return fail("已有生成任务在运行，请等待完成或先取消", status=409)
    data = parse_body(request)
    code_path, base_url = str(data.get("code_path") or "").strip(), str(data.get("base_url") or "").strip()
    error = reverse.validate_target(project, code_path, base_url)
    if error:
        return fail(error)
    job = reverse.start_job(project, code_path=code_path, base_url=base_url, user=operator,
                            username=str(data.get("username") or ""), password=str(data.get("password") or ""),
                            upgrade_existing=bool(data.get("upgrade_existing", False)))
    from apps.core.audit import log_audit
    log_audit(operator, "requirement.reverse_generate", "requirement_reverse_job", job.id,
              {"project_id": project.id, "code_path": code_path, "base_url": base_url})
    return ok(reverse.serialize(job), status=201)


@csrf_exempt
def reverse_job_cancel(request, project_id: int, reverse_id: int):
    from django.utils import timezone
    from . import reverse
    from .models import RequirementReverseJob

    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    job = get_object_or_404(RequirementReverseJob, id=reverse_id, project_id=project_id)
    if not can_write_project(current_operator(request), job.project):
        return fail("无项目写权限", status=403)
    RequirementReverseJob.objects.filter(id=job.id, status="running").update(
        status="cancelled", stage="已取消", finished_at=timezone.now())
    job.refresh_from_db()
    return ok(reverse.serialize(job))


def reverse_job_document(request, project_id: int, reverse_id: int):
    from .models import RequirementReverseJob

    job = get_object_or_404(RequirementReverseJob, id=reverse_id, project_id=project_id)
    if not job.document:
        return fail("该任务没有生成规格书", status=404)
    return ok({"title": job.document.title, "content": job.document.content})
