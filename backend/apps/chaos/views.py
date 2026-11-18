from django.shortcuts import get_object_or_404
from apps.core.api import ok, parse_body, current_operator
from apps.projects.models import Project
from .models import ChaosRun
from . import services

TOXICS = {"latency", "bandwidth", "timeout", "slicer"}


def chaos_runs_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    if request.method == "POST":
        data = parse_body(request)
        toxic_type = data.get("toxic_type", "latency")
        if toxic_type not in TOXICS:
            raise ValueError("toxic_type 只能是 latency / bandwidth / timeout / slicer")
        target_url = (data.get("target_url") or "").strip()
        if not target_url:
            raise ValueError("需要 target_url")
        run = services.run_chaos(
            project, name=data.get("name", ""), target_url=target_url, toxic_type=toxic_type,
            params=data.get("params") or {}, expectation=data.get("expectation") or {"mode": "completes"},
            user=current_operator(request))
        return ok(services.serialize(run), status=201)
    runs = ChaosRun.objects.filter(project=project)[:50]
    return ok({"runs": [services.serialize(r) for r in runs]})
