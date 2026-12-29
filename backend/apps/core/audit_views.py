"""审计日志只读查询：按项目（detail.project_id）与动作过滤。"""
from __future__ import annotations

from apps.core.api import ok
from .project_visibility import visible_audit_logs


def list_audit_logs(request):
    try:
        limit = int(request.GET.get("limit", "50"))
    except (TypeError, ValueError):
        limit = 50
    limit = max(1, min(limit, 200))
    qs = visible_audit_logs()
    project_id = request.GET.get("project_id")
    if project_id:
        try:
            qs = qs.filter(detail__project_id=int(project_id))
        except ValueError:
            qs = qs.none()
    action = request.GET.get("action")
    if action:
        qs = qs.filter(action=action)
    logs = [{
        "id": log.id,
        "actor": log.actor.username if log.actor else None,
        "action": log.action,
        "object_type": log.object_type,
        "object_id": log.object_id,
        "detail": log.detail,
        "created_at": log.created_at.isoformat() if log.created_at else None,
    } for log in qs[:limit]]
    return ok({"logs": logs})
