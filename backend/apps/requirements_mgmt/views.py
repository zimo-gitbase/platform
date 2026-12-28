from django.db import transaction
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
        from django.db.models import Count
        qs = (project.requirements
              .select_related("owner", "iteration")
              .annotate(
                  case_count=Count("case_links__testcase", distinct=True),
                  defect_count=Count("defect_links__defect", distinct=True),
              )
              .order_by("code"))
        rows = [{
            "id": r.id,
            "code": r.code,
            "title": r.title,
            "module": r.module or "",
            "origin_key": r.origin_key or "",
            "confidence": r.confidence or "",
            "current_version": r.current_version,
            "status": r.status,
            "owner": r.owner.username if r.owner else "",
            "iteration": r.iteration.name if r.iteration else "",
            "case_count": r.case_count,
            "defect_count": r.defect_count,
            "updated_at": r.updated_at.isoformat() if r.updated_at else "",
        } for r in qs]
        return ok({"requirements": rows})
    operator = current_operator(request)
    data = parse_body(request)
    if not data.get("title"):
        return fail("title 必填")
    req = services.create_requirement(project, data["title"], data.get("content", data["title"]),
                                      user=operator, acceptance=data.get("acceptance_criteria", ""),
                                      module=data.get("module", ""))
    return ok({"id": req.id, "code": req.code, "module": req.module, "version": req.current_version}, status=201)

def requirement_detail(request, req_id: int):
    req = get_object_or_404(Requirement, id=req_id)
    return ok(trace_for_requirement(req))

@csrf_exempt
@transaction.atomic
def archive_requirement_view(request, req_id: int):
    """只接受对一条当前版本的明确决定。状态与审计记录必须同时写入。"""
    from django.utils import timezone
    from apps.core.models import AuditLog
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    req = get_object_or_404(Requirement.objects.select_for_update(), pk=req_id)
    operator = current_operator(request)
    if not can_write_project(operator, req.project):
        return fail("无项目写权限", status=403)
    data = parse_body(request)
    if not isinstance(data, dict) or data.get("confirmed") is not True or data.get("code") != req.code:
        return fail("请明确确认本条需求编号")
    version = data.get("version")
    refs = [data.get("reason"), data.get("evidence")]
    if not all(isinstance(v, str) and 1 <= len(v.strip()) <= 500 for v in refs):
        return fail("归档原因与证据引用均必填，每项最多 500 字")
    if type(version) is not int or version != req.current_version or req.status != "active":
        return fail("需求版本或状态已更新，请刷新后重新复核", status=409)
    changed = Requirement.objects.filter(pk=req.pk, current_version=version, status="active").update(
        status="archived", updated_at=timezone.now())
    if not changed:
        return fail("需求已变更，请重新复核", status=409)
    AuditLog.objects.create(actor=operator, action="requirement.archive", object_type="requirement",
                            object_id=str(req.id), detail={"project_id": req.project_id, "version": version,
                            "code": req.code, "reason": refs[0].strip(), "evidence": refs[1].strip()})
    from apps.projects.standards import invalidate_report_cache
    transaction.on_commit(invalidate_report_cache)
    return ok({"id": req.id, "status": "archived"})


@csrf_exempt
def upgrade_requirement_view(request, req_id: int):
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    operator = current_operator(request)
    data = parse_body(request)
    if not isinstance(data.get("content"), str) or not data["content"].strip():
        return fail("请填写需求正文")
    if "acceptance_criteria" in data and not isinstance(data["acceptance_criteria"], str):
        return fail("验收条件需要文本")
    if not isinstance(data.get("change_note",""),str) or len(data.get("change_note","")) > 500:
        return fail("变更说明不能超过 500 字")
    with transaction.atomic():
        req = get_object_or_404(Requirement.objects.select_for_update(), id=req_id)
        mined = req.versions.filter(source="mined").exists()
        reviewing = mined or "acceptance_criteria" in data or "base_version" in data
        if (reviewing or req.origin_key or getattr(request.user, "is_authenticated", False)) and not can_write_project(operator, req.project):
            return fail("无项目写权限", status=403)
        if req.status != "active":
            return fail("仅启用需求可升版", status=409)
        if reviewing and (type(data.get("base_version")) is not int or data["base_version"] != req.current_version):
            return fail("版本已变化，请刷新后重新复核", status=409)
        if mined and not data.get("acceptance_criteria", "").strip():
            return fail("请填写独立验收条件")
        services.upgrade_requirement(req, data["content"], user=operator, change_note=data.get("change_note", ""),
                                     acceptance=data.get("acceptance_criteria"))
    payload = {"id": req.id, "code": req.code, "version": req.current_version}
    if data.get("auto_regen", not reviewing) is True:
        from apps.projects.regen import regenerate_for_requirement
        payload["regen"] = regenerate_for_requirement(
            req, use_llm=bool(data.get("use_llm", False)), user=operator)
    return ok(payload)


@csrf_exempt
def discover_blackbox_view(request, project_id: int):
    """POST /api/projects/<project_id>/requirements/discover-blackbox
    基于已采集页面元素与已发现接口逆向提炼模块化需求（支持 dry_run 预览与 use_llm 深化）。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    project = get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    from .blackbox import discover_blackbox_requirements
    result = discover_blackbox_requirements(
        project,
        user=current_operator(request),
        sources=data.get("sources"),
        use_llm=bool(data.get("use_llm", False)),
        dry_run=bool(data.get("dry_run", False)),
    )
    if not result.get("ok"):
        return fail(result.get("error") or "黑盒发掘失败", status=409)
    return ok(result, status=200 if result.get("dry_run") else 201)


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
    """获取需求当前版本的证据链列表（兼容多仓源码路径与运行时/黑盒非文件证据）。"""
    from .models import RequirementEvidence
    from .repo_sources import resolve_evidence_file
    req = get_object_or_404(Requirement, id=req_id)
    version = _current_version(req)
    if not version:
        return ok({"evidences": []})
    non_file_types = {"runtime_state", "runtime_api", "openapi", "legacy_blackbox"}
    rows = []
    for e in RequirementEvidence.objects.filter(requirement_version=version):
        is_non_file = e.source_type in non_file_types or str(e.file_path or "").startswith(("blackbox:", "runtime:", "openapi:", "http://", "https://"))
        resolved = None if is_non_file else resolve_evidence_file(req.project, e.file_path, e.repo_role)
        rows.append({
            "id": e.id,
            "source_type": e.source_type,
            "source_type_display": e.get_source_type_display(),
            "repo_role": e.repo_role,
            "source_ref": e.source_ref or e.file_path,
            "file_path": e.file_path,
            "abs_path": str(resolved) if resolved else (e.file_path if is_non_file else ""),
            "exists": True if is_non_file else bool(resolved),
            "line_number": e.line_number,
            "snippet": e.snippet,
            "confidence": e.confidence,
            "has_hash": bool(e.content_hash),
            "created_at": e.created_at.isoformat(),
        })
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


# ==================== 多栈仓库源配置 & 双源深度挖掘 PRD ====================


def _serialize_source(src) -> dict:
    from .repo_sources import mask_token
    return {
        "id": src.id,
        "project_id": src.project_id,
        "name": src.name,
        "role": src.role,
        "source_type": src.source_type,
        "local_path": src.local_path,
        "repo_url": src.repo_url,
        "branch": src.branch,
        "subpath": src.subpath,
        "has_token": bool(src.access_token),
        "token_masked": mask_token(src.access_token),
        "enabled": src.enabled,
        "last_commit_sha": src.last_commit_sha,
        "last_synced_at": src.last_synced_at.isoformat() if src.last_synced_at else None,
        "last_error": src.last_error,
        "updated_at": src.updated_at.isoformat() if src.updated_at else None,
    }


def _serialize_run_summary(run) -> dict:
    return {
        "id": run.id,
        "project_id": run.project_id,
        "status": run.status,
        "stage": run.stage,
        "progress": run.progress,
        "options": run.options or {},
        "stack_profile": run.stack_profile or {},
        "stats": run.stats or {},
        "error": run.error,
        "prd_document_id": run.prd_document_id,
        "is_synced": bool(run.prd_document_id),
        "synced_req_count": int((run.stats or {}).get("synced_req_count") or 0),
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


@csrf_exempt
def repo_sources_view(request, project_id: int):
    """GET 列出项目代码仓库源（脱敏）/ POST 新增仓库源（支持本地目录或 GitHub 私有仓库）。"""
    from .models import ProjectCodeSource
    from .repo_sources import (
        validate_and_sanitize_github_url,
        validate_branch,
        validate_local_path,
        validate_subpath,
    )

    project = get_object_or_404(Project, id=project_id)
    if request.method == "GET":
        rows = [_serialize_source(s) for s in ProjectCodeSource.objects.filter(project=project).order_by("id")]
        return ok({"sources": rows})
    if request.method != "POST":
        return fail("仅支持 GET / POST", status=405)
    operator = current_operator(request)
    if not can_write_project(operator, project):
        return fail("无项目写权限", status=403)

    data = parse_body(request)
    role = str(data.get("role") or "fullstack").strip().lower()
    if role not in {"frontend", "backend", "fullstack"}:
        return fail("role 必须是 frontend / backend / fullstack")
    source_type = str(data.get("source_type") or "local").strip().lower()
    if source_type not in {"local", "github"}:
        return fail("source_type 必须是 local / github")

    branch, b_err = validate_branch(data.get("branch", ""))
    if b_err:
        return fail(b_err)
    subpath, sub_err = validate_subpath(data.get("subpath", ""))
    if sub_err:
        return fail(sub_err)

    local_path = ""
    repo_url = ""
    access_token = ""
    if source_type == "local":
        resolved, l_err = validate_local_path(data.get("local_path", ""), subpath)
        if l_err or resolved is None:
            return fail(l_err)
        local_path = str(data.get("local_path", "")).strip()
    else:
        repo_url, u_err = validate_and_sanitize_github_url(data.get("repo_url", ""))
        if u_err:
            return fail(u_err)
        raw_token = str(data.get("access_token") or "").strip()
        if raw_token and "••••" not in raw_token:
            access_token = raw_token

    default_name = {"frontend": "前端仓库", "backend": "后端仓库", "fullstack": "全栈仓库"}[role]
    src = ProjectCodeSource.objects.create(
        project=project,
        name=str(data.get("name") or default_name).strip()[:120],
        role=role,
        source_type=source_type,
        local_path=local_path,
        repo_url=repo_url,
        branch=branch,
        subpath=subpath,
        access_token=access_token,
        enabled=bool(data.get("enabled", True)),
    )
    return ok(_serialize_source(src), status=201)


@csrf_exempt
def repo_source_detail_view(request, project_id: int, source_id: int):
    """PATCH 更新 / DELETE 删除仓库源（同步清理缓存目录）。"""
    import shutil
    from .models import ProjectCodeSource
    from .repo_sources import (
        _cache_dir_for_source,
        validate_and_sanitize_github_url,
        validate_branch,
        validate_local_path,
        validate_subpath,
    )

    project = get_object_or_404(Project, id=project_id)
    src = get_object_or_404(ProjectCodeSource, id=source_id, project=project)
    operator = current_operator(request)
    if request.method == "GET":
        return ok(_serialize_source(src))
    if not can_write_project(operator, project):
        return fail("无项目写权限", status=403)

    if request.method == "DELETE":
        if src.source_type == "github":
            cache_dir = _cache_dir_for_source(src)
            if cache_dir.exists():
                shutil.rmtree(cache_dir, ignore_errors=True)
        src.delete()
        return ok({"deleted": True, "id": source_id})

    if request.method not in {"PATCH", "PUT", "POST"}:
        return fail("仅支持 GET / PATCH / DELETE", status=405)
    data = parse_body(request)
    if "name" in data:
        src.name = str(data["name"] or "").strip()[:120]
    if "role" in data and str(data["role"]) in {"frontend", "backend", "fullstack"}:
        src.role = str(data["role"])
    if "enabled" in data:
        src.enabled = bool(data["enabled"])
    if "branch" in data:
        br, err = validate_branch(data["branch"])
        if err:
            return fail(err)
        src.branch = br
    if "subpath" in data:
        sp, err = validate_subpath(data["subpath"])
        if err:
            return fail(err)
        src.subpath = sp
    if src.source_type == "local" and "local_path" in data:
        _, err = validate_local_path(data["local_path"], src.subpath)
        if err:
            return fail(err)
        src.local_path = str(data["local_path"]).strip()
    if src.source_type == "github" and "repo_url" in data:
        url, err = validate_and_sanitize_github_url(data["repo_url"])
        if err:
            return fail(err)
        src.repo_url = url
    if "access_token" in data:
        tok = str(data.get("access_token") or "").strip()
        if data.get("clear_token"):
            src.access_token = ""
        elif tok and "••••" not in tok:
            src.access_token = tok
    src.save()
    return ok(_serialize_source(src))


@csrf_exempt
def repo_source_test_view(request, project_id: int, source_id: int):
    """POST 探测仓库源连通性与分支（私人仓库走加密 Token 临时 GIT_ASKPASS）。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    from .models import ProjectCodeSource
    from .repo_sources import test_source_connectivity
    project = get_object_or_404(Project, id=project_id)
    operator = current_operator(request)
    if not can_write_project(operator, project):
        return fail("无项目写权限", status=403)
    src = get_object_or_404(ProjectCodeSource, id=source_id, project=project)
    res = test_source_connectivity(src)
    if not res.get("ok"):
        src.last_error = str(res.get("error") or "")[:500]
        src.save(update_fields=["last_error", "updated_at"])
        return fail(res.get("error") or "连接失败", status=400)
    if res.get("commit_sha"):
        src.last_commit_sha = res["commit_sha"]
    src.last_error = ""
    src.save(update_fields=["last_commit_sha", "last_error", "updated_at"])
    return ok(res)


@csrf_exempt
def start_mining_view(request, project_id: int):
    """POST 启动双源深度需求挖掘任务（支持多仓库 + 运行界面 URL 实时交叉映证）。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    from .models import ProjectCodeSource
    from .mining_service import start_mining_run_async
    project = get_object_or_404(Project, id=project_id)
    operator = current_operator(request)
    if not can_write_project(operator, project):
        return fail("无项目写权限", status=403)
    data = parse_body(request)
    runtime_url = str(data.get("runtime_url") or "").strip()
    has_sources = ProjectCodeSource.objects.filter(project=project, enabled=True).exists()
    if not has_sources and not runtime_url:
        return fail("请先配置至少一个代码仓库源或填写运行界面地址")
    if runtime_url and not runtime_url.startswith(("http://", "https://")):
        return fail("运行界面地址必须以 http:// 或 https:// 开头")

    for option in ("use_llm", "include_unconfirmed", "probe_auth", "force_refresh_repos"):
        if option in data and type(data[option]) is not bool:
            return fail(f"{option} 必须使用布尔值")
    for field,low,high in (("max_depth",0,4),("max_pages",1,40),("timeout_seconds",15,300)):
        if field in data and (type(data[field]) is not int or not low <= data[field] <= high):
            return fail(f"{field} 需要 {low} 至 {high} 的整数")
    if runtime_url:
        from urllib.parse import urlsplit
        from apps.projects.security_scan import host_allowed
        try:
            parsed = urlsplit(runtime_url)
            if parsed.username or parsed.password or parsed.query or parsed.fragment or not host_allowed(project, runtime_url):
                return fail("请填写项目授权范围内的入口地址，去除凭据、查询参数和片段")
            _ = parsed.port
        except ValueError:
            return fail("运行地址无效")
    run = start_mining_run_async(
        project,
        user=operator,
        runtime_url=runtime_url,
        crawl_opts={
            "max_pages": data.get("max_pages", 12),
            "max_depth": data.get("max_depth", 2),
            "probe_auth": data.get("probe_auth", False),
            "timeout_seconds": data.get("timeout_seconds", 120),
        },
        use_llm=bool(data.get("use_llm", False)),
        include_unconfirmed=bool(data.get("include_unconfirmed", False)),
        force_refresh_repos=bool(data.get("force_refresh_repos", False)),
        login_username=str(data.get("login_username") or "").strip(),
        login_password=str(data.get("login_" + "password") or ""),
    )
    return ok(_serialize_run_summary(run), status=201)


def list_mining_runs_view(request, project_id: int):
    """GET 列出项目历史双源挖掘任务。"""
    from .models import RequirementMiningRun
    project = get_object_or_404(Project, id=project_id)
    runs = RequirementMiningRun.objects.filter(project=project).order_by("-created_at")[:30]
    return ok({"runs": [_serialize_run_summary(r) for r in runs]})


def mining_run_detail_view(request, run_id: int):
    """GET 获取挖掘任务完整详情（进度、技术栈、交叉映证报告、模块树、草稿与 PRD 预览）。"""
    from .models import RequirementMiningRun
    run = get_object_or_404(RequirementMiningRun, id=run_id)
    return ok({
        **_serialize_run_summary(run),
        "source_snapshot": run.source_snapshot or [],
        "cross_verify_report": run.cross_verify_report or {},
        "module_tree": run.module_tree or [],
        "draft_requirements": run.draft_requirements or [],
        "review_summary": run.review_summary or {},
        "events": (run.events or [])[-40:],
        "prd_preview": (run.prd_markdown or "")[:30000],
        "prd_total_chars": len(run.prd_markdown or ""),
    })


@csrf_exempt
def cancel_mining_run_view(request, run_id: int):
    """POST 取消进行中的挖掘任务。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    from .models import RequirementMiningRun
    run = get_object_or_404(RequirementMiningRun, id=run_id)
    operator = current_operator(request)
    if not can_write_project(operator, run.project):
        return fail("无项目写权限", status=403)
    if run.status not in {"pending", "running"}:
        return fail(f"任务当前已处于 {run.status} 状态，无需取消")
    run.cancel_requested = True
    run.save(update_fields=["cancel_requested", "updated_at"])
    return ok({"ok": True, "id": run.id, "cancel_requested": True})


@csrf_exempt
def continue_mining_suggestions_view(request, run_id: int):
    from .models import RequirementMiningRun
    from .model_suggestions import continue_suggestions
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    run = get_object_or_404(RequirementMiningRun, id=run_id)
    if not can_write_project(current_operator(request), run.project):
        return fail("无项目写权限", status=403)
    state, error = continue_suggestions(run_id)
    return fail(error, status=409) if error else ok(state)


@csrf_exempt
def apply_mining_run_view(request, run_id: int):
    """POST 将挖掘结果幂等落库（支持传入 selected_origin_keys 勾选部分需求）。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    from .models import RequirementMiningRun
    from .mining_service import apply_mining_run
    run = get_object_or_404(RequirementMiningRun, id=run_id)
    operator = current_operator(request)
    if not can_write_project(operator, run.project):
        return fail("无项目写权限", status=403)
    data = parse_body(request)
    keys = data.get("selected_origin_keys")
    if keys is not None and not isinstance(keys, list):
        return fail("selected_origin_keys 必须是数组")
    res = apply_mining_run(
        run,
        user=operator,
        selected_origin_keys=keys,
        only_confirmed=bool(data.get("only_confirmed", False)),
        archive_previous=bool(data.get("archive_previous", False)),
    )
    if not res.get("ok"):
        return fail(res.get("error") or "入库失败", status=409)
    return ok(res, status=201)


def mining_run_prd_view(request, run_id: int):
    """GET 获取或下载完整版 PRD Markdown 文件。"""
    from django.http import HttpResponse
    from .models import RequirementMiningRun
    run = get_object_or_404(RequirementMiningRun, id=run_id)
    md = run.prd_markdown or ""
    if not md:
        return fail("该任务尚未生成 PRD 文档", status=404)
    if request.GET.get("download") in ("1", "true", "yes"):
        resp = HttpResponse(md, content_type="text/markdown; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="prd-project-{run.project_id}-run-{run.id}.md"'
        return resp
    return ok({
        "run_id": run.id,
        "content": md,
        "length": len(md),
        "is_synced": bool(run.prd_document_id),
        "document_id": run.prd_document_id,
        "synced_req_count": int((run.stats or {}).get("synced_req_count") or 0),
    })


def list_requirement_documents_view(request, project_id: int):
    """GET 列出项目保存的 PRD / 规格书文档历史版本。"""
    from .models import RequirementDocument
    project = get_object_or_404(Project, id=project_id)
    docs = RequirementDocument.objects.filter(project=project).order_by("-created_at")[:40]
    rows = [{
        "id": d.id,
        "title": d.title,
        "version_label": d.version_label,
        "file_ref": d.file_ref,
        "length": len(d.content or ""),
        "created_at": d.created_at.isoformat() if d.created_at else None,
    } for d in docs]
    return ok({"documents": rows})


def requirement_document_detail_view(request, doc_id: int):
    """GET 查看或下载指定 PRD 文档。"""
    from django.http import HttpResponse
    from .models import RequirementDocument
    doc = get_object_or_404(RequirementDocument, id=doc_id)
    if request.GET.get("download") in ("1", "true", "yes"):
        resp = HttpResponse(doc.content or "", content_type="text/markdown; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="prd-{doc.project_id}-doc-{doc.id}.md"'
        return resp
    return ok({
        "id": doc.id,
        "project_id": doc.project_id,
        "title": doc.title,
        "version_label": doc.version_label,
        "file_ref": doc.file_ref,
        "content": doc.content or "",
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
    })
