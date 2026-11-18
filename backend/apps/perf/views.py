from django.shortcuts import get_object_or_404
from apps.core.api import ok, parse_body, current_operator
from apps.projects.models import Project
from .models import PerfRun
from . import services


def perf_runs_view(request, project_id: int):
    project = get_object_or_404(Project, id=project_id)
    if request.method == "POST":
        data = parse_body(request)
        kind = data.get("kind", "k6")
        if kind not in ("k6", "lighthouse"):
            raise ValueError("kind 只能是 k6 或 lighthouse")
        target_url = (data.get("target_url") or "").strip()
        if not target_url:
            raise ValueError("需要 target_url")
        config = {k: data[k] for k in ("vus", "duration_s", "p95_ms", "error_rate_max",
                                       "method", "min_score") if k in data}
        run = services.run_perf_check(project, kind=kind, target_url=target_url,
                                      config=config, user=current_operator(request))
        return ok(services.serialize(run), status=201)
    runs = PerfRun.objects.filter(project=project)[:50]
    return ok({"runs": [services.serialize(r) for r in runs]})
