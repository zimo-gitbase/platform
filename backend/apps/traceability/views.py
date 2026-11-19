from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from apps.core.api import ok
from apps.projects.models import Project
from .services import build_matrix, build_matrix_csv

def traceability_matrix(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    return ok(build_matrix(project))

def traceability_export(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    resp = HttpResponse(build_matrix_csv(project), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="traceability-{project_id}.csv"'
    return resp
