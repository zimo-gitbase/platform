from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt

from apps.core.api import ok, parse_body, current_operator
from apps.projects.models import Project

from . import services
from .models import PipelineRun, SupervisorBrief
from .report import build_report_html, build_report_md


@csrf_exempt
def pipeline_runs_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    if request.method == "POST":
        data = parse_body(request)
        run = services.start_pipeline(project, data.get("config") or {},
                                      user=current_operator(request),
                                      name=data.get("name", ""))
        return ok(services.serialize(run), status=201)
    runs = PipelineRun.objects.filter(project=project)[:50]
    return ok({"runs": [services.serialize(r) for r in runs]})


def pipeline_run_detail(request, run_id: int):
    run = get_object_or_404(PipelineRun, id=run_id)
    return ok(services.serialize(run))


def pipeline_report_view(request, run_id: int):
    run = get_object_or_404(PipelineRun, id=run_id)
    if request.GET.get("format") == "html":
        return HttpResponse(build_report_html(run), content_type="text/html; charset=utf-8")
    return HttpResponse(build_report_md(run), content_type="text/markdown; charset=utf-8")


@csrf_exempt
def supervisor_brief_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    data = parse_body(request)
    run = None
    if data.get("pipeline_run_id"):
        run = get_object_or_404(PipelineRun, id=data["pipeline_run_id"], project=project)
    brief = services.generate_brief(project, run=run, user=current_operator(request))
    return ok(services.serialize_brief(brief), status=201)


def supervisor_briefs_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    briefs = SupervisorBrief.objects.filter(project=project)[:20]
    return ok({"briefs": [services.serialize_brief(b) for b in briefs]})
