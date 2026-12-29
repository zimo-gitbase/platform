"""正式登录：首次设置 Owner、账号密码登录签发 Token、退出、成员管理。

规则：
- 系统无任何用户时处于「待设置」状态，/api/auth/setup 创建第一个 Owner（之后关闭）。
- 登录返回 Bearer Token，前端与插件放在 Authorization 头里；服务端只存哈希。
- PLATFORM_AUTH_REQUIRED=0 时为本地免登录模式（仅限开发/自动化测试）。
"""
from __future__ import annotations
import hashlib, secrets
from django.contrib.auth import authenticate, get_user_model
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.http import JsonResponse
from .api import ok, fail, parse_body
from .models import ApiToken

User = get_user_model()

def _issue_token(user, name: str = "web") -> str:
    raw = secrets.token_urlsafe(32)
    ApiToken.objects.create(user=user, key_hash=hashlib.sha256(raw.encode()).hexdigest(), name=name)
    return raw

def resolve_token(request):
    """从 Authorization: Bearer <token> 解析用户，无效返回 None。"""
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    digest = hashlib.sha256(header[7:].strip().encode()).hexdigest()
    token = ApiToken.objects.select_related("user").filter(key_hash=digest).first()
    if token is None:
        return None
    token.last_used_at = timezone.now()
    token.save(update_fields=["last_used_at"])
    return token.user

def setup_done() -> bool:
    """已初始化 = 存在设过密码的账号（免登录模式自动建的 steven 是无密码占位，不算）。"""
    return any(u.password and not u.password.startswith("!") for u in User.objects.all())

@csrf_exempt
def setup_view(request):
    if setup_done():
        return fail("系统已完成初始化，请直接登录", status=403)
    data = parse_body(request)
    username = (data.get("username") or "steven").strip()
    password = data.get("password") or ""
    if len(password) < 6:
        return fail("密码至少 6 位")
    user = User.objects.create_user(username=username, password=password, is_staff=True)
    return ok({"token": _issue_token(user), "username": user.username}, status=201)

@csrf_exempt
def login_view(request):
    data = parse_body(request)
    user = authenticate(username=data.get("username", ""), password=data.get("password", ""))
    if user is None:
        return fail("用户名或密码不正确", status=401)
    return ok({"token": _issue_token(user), "username": user.username})

@csrf_exempt
def reset_password_view(request):
    """忘记密码直接重置并签发新 Token（本地开发默认开启；生产可设 PLATFORM_ALLOW_PASSWORD_RESET=0 关闭）。"""
    import os
    from .models import AuditLog

    if request.method != "POST":
        return fail("Method not allowed", status=405)
    if os.environ.get("PLATFORM_ALLOW_PASSWORD_RESET", "1").strip().lower() in ("0", "false", "no", "off"):
        return fail("当前环境已关闭自助重置密码，请联系管理员", status=403)
    data = parse_body(request)
    username = (data.get("username") or "").strip()
    password = data.get("password") or data.get("new_password") or ""
    if not username:
        return fail("请输入用户名")
    if len(password) < 6:
        return fail("新密码至少 6 位")
    user = User.objects.filter(username=username).first()
    if user is None:
        return fail("账号不存在", status=404)
    if not user.is_active:
        return fail("该账号已被禁用", status=403)
    user.set_password(password)
    user.save(update_fields=["password"])
    ApiToken.objects.filter(user=user).delete()
    try:
        AuditLog.objects.create(
            actor=user,
            action="password_reset",
            object_type="user",
            object_id=str(user.id),
            detail={"username": user.username},
        )
    except Exception:
        pass
    return ok({"token": _issue_token(user), "username": user.username})

@csrf_exempt
def logout_view(request):
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        digest = hashlib.sha256(header[7:].strip().encode()).hexdigest()
        ApiToken.objects.filter(key_hash=digest).delete()
    return ok({"logged_out": True})

def me_view(request):
    from django.conf import settings as dj_settings
    user = resolve_token(request) or getattr(request, "user", None)
    return ok({
        "setup_needed": not setup_done(),
        "auth_required": bool(getattr(dj_settings, "PLATFORM_AUTH_REQUIRED", True)),
        "username": user.username if user is not None and user.is_authenticated else "",
        "is_staff": bool(user is not None and user.is_authenticated and user.is_staff),
    })

@csrf_exempt
def users_view(request):
    if request.method == "GET":
        rows = [{"id": u.id, "username": u.username, "is_staff": u.is_staff, "is_active": u.is_active}
                for u in User.objects.all().order_by("id")]
        return ok({"users": rows})
    actor = resolve_token(request) or getattr(request, "user", None)
    if actor is None or not actor.is_authenticated or not actor.is_staff:
        return fail("只有管理员（Owner）可以创建账号", status=403)
    data = parse_body(request)
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if not username or len(password) < 6:
        return fail("用户名必填，密码至少 6 位")
    if User.objects.filter(username=username).exists():
        return fail("用户名已存在")
    user = User.objects.create_user(username=username, password=password,
                                    is_staff=bool(data.get("is_staff")))
    return ok({"id": user.id, "username": user.username}, status=201)


@csrf_exempt
def last_project_view(request):
    """读写当前登录用户最后切换的仍可访问项目 ID。"""
    from django.db.models import Q
    from .models import AuditLog
    from apps.projects.models import Project

    if request.method not in ("GET", "POST"):
        return JsonResponse({"error": "Method not allowed"}, status=405)

    user = getattr(request, "user", None)
    if not getattr(user, "is_authenticated", False):
        user = resolve_token(request)
    if user is None or not getattr(user, "is_authenticated", False):
        return JsonResponse({"ok": True, "project_id": None})
    projects = Project.objects.all()  # default scope excludes soft-deleted projects
    if not user.is_superuser:
        projects = projects.filter(Q(owner=user) | Q(members__user=user)).distinct()

    if request.method == "POST":
        data = parse_body(request)
        raw = data.get("project_id") if isinstance(data, dict) else None
        try:
            if isinstance(raw, bool) or not isinstance(raw, (str, int)):
                raise ValueError("invalid project id")
            pid = int(raw)
        except (ValueError, TypeError):
            return fail("无效项目", status=400)
        if not projects.filter(pk=pid).exists():
            return fail("项目不存在或不可访问", status=404)
        AuditLog.objects.create(
            actor=user, action="last_project_select", object_type="project",
            object_id=str(pid), detail={"project_id": pid},
        )
        return JsonResponse({"ok": True, "project_id": pid})

    # Only this user's project-selection audits are relevant. The general audit
    # viewer additionally resolves arbitrary model IDs, which is unnecessary
    # and expensive for restoring a navigation preference.
    ids = [str(pk) for pk in projects.values_list("pk", flat=True)]
    row = (AuditLog.objects.filter(actor=user, action="last_project_select",
                                   object_type="project", object_id__in=ids)
           .order_by("-created_at", "-pk").first())
    return JsonResponse({"ok": True, "project_id": int(row.object_id) if row else None})
