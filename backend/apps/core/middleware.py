"""API 错误统一 JSON 化：/api/ 路径下的 404 与未处理异常一律返回 JSON，
避免前端拿到 Django 的 HTML 错误页而无法解析、用户只看到一片报错。

另含 ``MetricsMiddleware``：/api/ 请求的计数与耗时采集（见 ``apps/core/metrics.py``）。
"""
import logging
import time

from django.http import JsonResponse, Http404

from .logging import (
    REQUEST_ID_HEADER,
    new_request_id,
    normalize_request_id,
    reset_request_id,
    set_request_id,
)

logger = logging.getLogger("platform.metrics")

# /api/metrics 自身不计数：否则每次抓取都会污染 http_requests_total，
# 抓取间隔一变指标就跟着变，无法用来算真实流量。
METRICS_PATH = "/api/metrics"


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
    # /api/metrics 匿名可读：Prometheus 抓取走不了登录流程，且该端点只返回聚合数字。
    ALLOW_PREFIXES = ("/api/auth/", "/api/health", "/api/metrics")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings as dj_settings
        path = request.path
        if path.startswith("/api/") and not path.startswith(self.ALLOW_PREFIXES):
            # AI Master SSE 订阅接口（浏览器 EventSource 无法携带 Authorization 头），交由视图校验一次性 ticket
            if path.startswith("/api/aimaster/sessions/") and path.endswith("/stream/") and request.GET.get("ticket"):
                return self.get_response(request)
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


class MetricsMiddleware:
    """采集 /api/ 请求数（method,status）与耗时，供 ``/api/metrics`` 输出。

    - **不改变响应**：只在 ``get_response`` 前后计时并记录，原样返回；
      记录失败也只打日志，绝不因为观测而打断业务。
    - 排除 ``/api/metrics`` 自身（抓取动作不算业务流量）。
    - 标签只有 method + status，不落原始路径：避免高基数与 ID 泄露。
    - 放在 MIDDLEWARE 最前面，才看得到 TokenAuthMiddleware 直接返回的 401/403
      以及 ApiErrorMiddleware 兜底后的 500。
    """

    EXEMPT_PATHS = (METRICS_PATH, METRICS_PATH + "/")

    def __init__(self, get_response):
        self.get_response = get_response

    def _counted(self, path: str) -> bool:
        if not path.startswith("/api/"):
            return False
        return not any(path == p for p in self.EXEMPT_PATHS)

    def __call__(self, request):
        if not self._counted(request.path):
            return self.get_response(request)

        from .metrics import record_http_request

        method = request.method or "UNKNOWN"
        started = time.perf_counter()
        try:
            response = self.get_response(request)
        except Exception:
            # 异常本身由 ApiErrorMiddleware 负责转 JSON；这里先记一次 500 再放行，
            # 保证真正抛到最外层的错误也留痕。
            try:
                record_http_request(method, 500, time.perf_counter() - started)
            except Exception:  # pragma: no cover - 观测失败不影响业务
                logger.warning("指标记录失败（异常路径）", exc_info=True)
            raise

        elapsed = time.perf_counter() - started
        try:
            record_http_request(method, response.status_code, elapsed)
        except Exception:  # pragma: no cover - 观测失败不影响业务
            logger.warning("指标记录失败", exc_info=True)
        return response


class RequestIdMiddleware:
    """请求级 request_id：透传或生成 ``X-Request-ID``，全链路日志自动带上（概念图纸缺口 17）。

    - 上游（nginx / 网关 / 前端）带了合法 ``X-Request-ID`` 就沿用，**同一笔请求跨服务同名**；
      缺失或不合法（超长、含换行等）则生成 32 位十六进制 uuid4。
    - 写入 contextvar：本次请求内所有 ``logger.*`` 调用（含被测业务、DB 慢查询告警）经
      ``JsonFormatter`` 输出时都会带 ``request_id``，不必逐个函数传参。
    - 响应头回写 ``X-Request-ID``：前端/压测工具报错时拿着这个值就能在日志里精确定位。
    - 放在 ``MIDDLEWARE`` 最外层：连 MetricsMiddleware 的计数、TokenAuth 直接返回的
      401/403 也在同一个 request_id 下留痕；``finally`` 保证异常路径也会清理上下文，
      不会串到下一个请求（gunicorn worker 是复用的）。
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = request.META.get("HTTP_X_REQUEST_ID") or request.headers.get(REQUEST_ID_HEADER)
        request_id = normalize_request_id(incoming) or new_request_id()
        token = set_request_id(request_id)
        request.request_id = request_id
        try:
            response = self.get_response(request)
        finally:
            reset_request_id(token)
        try:
            response[REQUEST_ID_HEADER] = request_id
        except Exception:  # pragma: no cover - 响应头写不进去（极少见）也不影响业务
            logger.warning("回写 X-Request-ID 失败", exc_info=True)
        return response
