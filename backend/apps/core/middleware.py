"""API 错误统一 JSON 化：/api/ 路径下的 404 与未处理异常一律返回 JSON，
避免前端拿到 Django 的 HTML 错误页而无法解析、用户只看到一片报错。"""
from django.http import JsonResponse, Http404


class ApiErrorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path.startswith("/api/") and response.status_code == 404:
            content_type = response.get("Content-Type", "")
            if "text/html" in content_type:
                return JsonResponse({"error": "资源不存在：请检查项目/用例/需求 ID 是否正确"},
                                    status=404)
        return response

    def process_exception(self, request, exception):
        if not request.path.startswith("/api/"):
            return None
        if isinstance(exception, Http404):
            return JsonResponse({"error": "资源不存在：请检查 ID 是否正确"}, status=404)
        return JsonResponse({"error": f"服务器内部错误：{exception}"}, status=500)
class TokenAuthMiddleware:
    """正式登录校验：/api/*（除登录/初始化/健康检查）必须带有效 Bearer Token。

    例外：系统尚无任何用户（待设置状态）时放行，方便完成首次初始化；
    PLATFORM_AUTH_REQUIRED=False 时整体放行（本地开发/自动化测试）。
    """
    ALLOW_PREFIXES = ("/api/auth/", "/api/health")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings as dj_settings
        path = request.path
        if path.startswith("/api/") and not path.startswith(self.ALLOW_PREFIXES):
            if getattr(dj_settings, "PLATFORM_AUTH_REQUIRED", True):
                from .auth_views import setup_done
                if setup_done():
                    from .auth_views import resolve_token
                    user = resolve_token(request)
                    if user is None:
                        return JsonResponse({"error": "未登录或登录已失效，请重新登录"},
                                            status=401, json_dumps_params={"ensure_ascii": False})
                    request.user = user
        return self.get_response(request)
