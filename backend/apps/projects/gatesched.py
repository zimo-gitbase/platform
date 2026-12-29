"""定时门禁：按项目配置的间隔跑 gate，结论落 ReleaseDecision。"""
from __future__ import annotations

from django.utils import timezone


def due_projects(now=None):
    from .models import Project
    now = now or timezone.now()
    out = []
    for project in Project.objects.filter(gate_enabled=True):
        if project.last_gate_at is None or \
                (now - project.last_gate_at).total_seconds() >= project.gate_interval_hours * 3600:
            out.append(project)
    return out


def run_due_gates(now=None) -> list[dict]:
    from .loop import gate
    from .models import ReleaseDecision, Project
    now = now or timezone.now()
    results = []
    for project in due_projects(now):
        if not Project.objects.filter(pk=project.pk).exists():continue
        try:
            out = gate(project, min_coverage=project.gate_min_coverage)
            ReleaseDecision.objects.create(project=project, verdict=out["verdict"],
                                           reasons=out["blockers"] + out["warnings"],
                                           evidence=out["evidence"], summary="", source="scheduled")
            project.last_gate_at = now
            project.save(update_fields=["last_gate_at", "updated_at"])
            results.append({"project": project.key, "verdict": out["verdict"], "passed": out["passed"]})
        except Exception as exc:  # 单个项目失败不影响其他项目
            results.append({"project": project.key, "error": str(exc)[:300]})
    return results
