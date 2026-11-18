from django.shortcuts import get_object_or_404
from apps.core.api import ok
from apps.projects.models import Project
from .services import build_matrix

def traceability_matrix(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    return ok(build_matrix(project))
