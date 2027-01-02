"""权限装饰器：基于 ProjectIsolationMiddleware 中的隔离逻辑提供函数级写权限检查。"""
from __future__ import annotations

from functools import wraps

from django.http import JsonResponse


def _can_write_project(request, project_id: int) -> bool:
    """检查 request.user 是否对 project_id 有写权限（Owner 或 owner/admin/tester 成员）。"""
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    from apps.projects.models import Project, ProjectMember
    if Project.objects.filter(id=project_id, owner=user).exists():
        return True
    return ProjectMember.objects.filter(
        project_id=project_id,
        user=user,
        role__in=("owner", "admin", "tester"),
    ).exists()



def can_delete_project(user, project) -> bool:
    """Permanent project deletion is reserved for its actual owner or an
    existing Django superuser, not a normal project admin/member or staff
    account. Both listing and destructive endpoints use this exact rule."""
    return bool(user and getattr(user, "pk", None) and getattr(user, "is_active", False) and
                (project.owner_id == user.pk or getattr(user, "is_superuser", False)))


def require_write_permission(project_param: str = "project_id"):
    """装饰器：检查当前用户对项目的写权限，失败返回 403。

    project_param 指定从哪个 URL kwarg 获取 project_id；
    若 URL 中无该参数（如通过 case_id 间接关联），则尝试从 POST body 中读取。
    """
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            # 1. 优先从 URL kwargs 取 project_id
            project_id = kwargs.get(project_param)
            # 2. 间接 ID 解析（case_id → project）
            if project_id is None:
                from apps.core.isolation import _resolve_project_id
                project_id = _resolve_project_id(kwargs)
            # 3. 若还没取到，从请求体取
            if project_id is None:
                try:
                    import json
                    body = json.loads(request.body or b"{}")
                    project_id = body.get(project_param)
                except Exception:
                    pass
            if project_id is not None:
                try:
                    project_id = int(project_id)
                except (TypeError, ValueError):
                    project_id = None
            if project_id is not None and not _can_write_project(request, project_id):
                return JsonResponse(
                    {"error": "无写权限（非项目成员）"},
                    status=403,
                    json_dumps_params={"ensure_ascii": False},
                )
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator
