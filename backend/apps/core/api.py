"""API 通用工具：JSON 解析、统一响应、当前操作者与项目权限。

权限模型（一人全权 -> 多人分工）：
- 未登录的本地开发请求，操作者自动落到平台 Owner（首个用户），保证 Steven 单人流程不被登录卡住。
- 已登录请求按 ProjectMember 角色校验：owner/admin/tester 可写，developer 可改自己被指派的 BUG，viewer 只读。
生产部署必须开启会话登录，本模块的角色校验逻辑不变。
"""
from __future__ import annotations
import json
from django.contrib.auth import get_user_model
from django.http import JsonResponse

def parse_body(request) -> dict:
    if not request.body:
        return {}
    try:
        return json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}

def ok(data, status: int = 200) -> JsonResponse:
    return JsonResponse(data, status=status, json_dumps_params={"ensure_ascii": False})

def fail(message: str, status: int = 400) -> JsonResponse:
    return JsonResponse({"error": message}, status=status, json_dumps_params={"ensure_ascii": False})

def current_operator(request):
    if getattr(request, "user", None) is not None and request.user.is_authenticated:
        return request.user
    user_model = get_user_model()
    user, _ = user_model.objects.get_or_create(username="steven", defaults={"is_staff": True})
    return user

def can_write_project(user, project) -> bool:
    if project.owner_id == user.id:
        return True
    member = project.members.filter(user=user).first()
    return bool(member and member.role in ("owner", "admin", "tester"))
