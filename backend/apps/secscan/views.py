from django.shortcuts import get_object_or_404
from apps.core.api import ok, parse_body, current_operator
from apps.projects.models import Project
from .models import SecurityRun
from . import services

ENGINES = {"zap", "semgrep", "osv", "gitleaks", "nuclei"}


def security_runs_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    if request.method == "POST":
        data = parse_body(request)
        engine = data.get("engine", "")
        if engine not in ENGINES:
            raise ValueError("engine 只能是 zap / semgrep / osv / gitleaks / nuclei")
        target = (data.get("target") or "").strip()
        if not target:
            raise ValueError("需要 target（zap/nuclei 为 URL，源码扫描为服务器本地目录）")
        run = services.run_security_scan(project, engine=engine, target=target,
                                         user=current_operator(request))
        return ok(services.serialize(run), status=201)
    runs = SecurityRun.objects.filter(project=project)[:50]
    return ok({"runs": [services.serialize(r) for r in runs]})


def security_run_ai_analyze_view(request, run_id: int):
    run = get_object_or_404(SecurityRun, id=run_id)
    if request.method != "POST":
        raise ValueError("仅支持 POST")
    from . import ai_analysis
    result = ai_analysis.analyze_run(run)
    if not result.get("ok"):
        raise ValueError(result.get("message", "AI 分析失败"))
    run.refresh_from_db()
    return ok({**services.serialize(run), "ai_message": result["message"]})


def ignore_findings_view(request, project_id: int):
    """批量忽略发现：POST {fingerprints: [...]}，把指纹并入对应引擎基线，之后不再算新增。"""
    project = get_object_or_404(Project, id=project_id)
    if request.method != "POST":
        raise ValueError("仅支持 POST")
    data = parse_body(request)
    return ok(services.ignore_findings(project, data.get("fingerprints") or [],
                                       user=current_operator(request)))


def security_baseline_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    if request.method == "POST":
        data = parse_body(request)
        engine = data.get("engine", "")
        if engine not in ENGINES:
            raise ValueError("engine 只能是 zap / semgrep / osv / gitleaks / nuclei")
        count = services.set_baseline(project, engine, user=current_operator(request))
        if count < 0:
            raise ValueError("该引擎尚无完成的扫描运行，无法设置基线")
        return ok({"engine": engine, "count": count})
    return ok({"baselines": services.baselines_summary(project)})
