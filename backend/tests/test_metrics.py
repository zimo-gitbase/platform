"""可观测性：内存指标注册表 + MetricsMiddleware + /api/metrics（概念图纸 §2.4 / 缺口 17）。

覆盖点（对应验收要求）：
1. 请求两次后，``/api/metrics`` 文本里含对应计数与耗时 sum/count；
2. 中间件不改变响应（状态码/内容/类型与未挂中间件时一致）；
3. ``/api/metrics`` 自身不计数；
4. 格式合法（HELP/TYPE + 样本、text/plain; version=0.0.4）；
5. 匿名可抓取（PLATFORM_AUTH_REQUIRED=True 且已有用户时也返回 200）；
6. 只记录 method/status，文本里不含路径参数（项目 ID 等）。
"""
import threading

from django.conf import settings as dj_settings
from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.test import Client, RequestFactory, TestCase, override_settings

from apps.core import metrics
from apps.core.middleware import METRICS_PATH, MetricsMiddleware


def _without_metrics_middleware():
    return [m for m in dj_settings.MIDDLEWARE if not m.endswith("MetricsMiddleware")]


class MetricsRegistryTest(TestCase):
    """纯注册表单元测试：计数、直方图、线程安全、渲染格式。"""

    def setUp(self):
        metrics.reset()

    def tearDown(self):
        metrics.reset()

    def test_counter_and_duration(self):
        metrics.record_http_request("GET", 200, 0.012)
        metrics.record_http_request("GET", 200, 0.020)
        metrics.record_http_request("POST", 404, 0.5)

        snap = metrics.snapshot()
        self.assertEqual(snap["requests"][("GET", "200")], 2)
        self.assertEqual(snap["requests"][("POST", "404")], 1)
        total, count, counts = snap["duration"][("GET", "200")]
        self.assertEqual(count, 2)
        self.assertAlmostEqual(total, 0.032, places=6)
        self.assertEqual(len(counts), len(metrics.DEFAULT_BUCKETS))

    def test_render_prometheus_format(self):
        metrics.record_http_request("GET", 200, 0.01)
        text = metrics.render_prometheus()

        self.assertIn("# HELP http_requests_total", text)
        self.assertIn("# TYPE http_requests_total counter", text)
        self.assertIn('http_requests_total{method="GET",status="200"} 1', text)
        self.assertIn("# TYPE http_request_duration_seconds histogram", text)
        self.assertIn(
            'http_request_duration_seconds_bucket{method="GET",status="200",le="+Inf"} 1', text)
        self.assertIn('http_request_duration_seconds_sum{method="GET",status="200"} 0.01', text)
        self.assertIn('http_request_duration_seconds_count{method="GET",status="200"} 1', text)

    def test_render_empty(self):
        text = metrics.render_prometheus()
        self.assertNotIn("{", text)  # 没有样本行，只有 HELP/TYPE 注释
        self.assertIn("# TYPE http_requests_total counter", text)

    def test_thread_safe_increments(self):
        metrics.inc_http_request("GET", 200)
        per_thread = 200

        def worker():
            for _ in range(per_thread):
                metrics.inc_http_request("GET", 200)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(metrics.snapshot()["requests"][("GET", "200")], 1 + 8 * per_thread)


class MetricsEndpointTest(TestCase):
    """端到端：中间件 + 视图。"""

    def setUp(self):
        metrics.reset()
        self.client = Client()

    def tearDown(self):
        metrics.reset()

    def _get_metrics(self):
        response = self.client.get(METRICS_PATH)
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/plain", response["Content-Type"])
        return response.content.decode("utf-8")

    def test_two_requests_are_counted(self):
        self.client.get("/api/health/")
        self.client.get("/api/health/")

        text = self._get_metrics()
        self.assertIn('http_requests_total{method="GET",status="200"} 2', text)
        self.assertIn('http_request_duration_seconds_count{method="GET",status="200"} 2', text)
        self.assertIn('http_request_duration_seconds_sum{method="GET",status="200"} ', text)

    def test_metrics_endpoint_is_not_counted(self):
        for _ in range(3):
            self._get_metrics()

        text = self._get_metrics()
        self.assertNotIn("http_requests_total{", text)
        self.assertNotIn("http_request_duration_seconds_bucket", text)

    def test_error_status_is_counted(self):
        response = self.client.get("/api/definitely-not-a-route")
        self.assertEqual(response.status_code, 404)

        text = self._get_metrics()
        self.assertIn('http_requests_total{method="GET",status="404"} 1', text)

    def test_middleware_does_not_change_response(self):
        preserved = "/api/health/"

        with override_settings(MIDDLEWARE=_without_metrics_middleware()):
            baseline = self.client.get(preserved)
        counted = self.client.get(preserved)
        self.assertEqual(baseline.status_code, counted.status_code)
        self.assertEqual(baseline["Content-Type"], counted["Content-Type"])
        self.assertEqual(baseline.content, counted.content)

    def test_metrics_endpoint_itself_unaffected_by_counting(self):
        first = self.client.get(METRICS_PATH)
        self.client.get("/api/health/")
        second = self.client.get(METRICS_PATH)
        self.assertEqual(first.status_code, second.status_code)
        self.assertEqual(first["Content-Type"], second["Content-Type"])

    def test_non_api_paths_are_not_counted(self):
        self.client.get("/admin/login/")
        text = self._get_metrics()
        self.assertNotIn("http_requests_total{", text)

    @override_settings(PLATFORM_AUTH_REQUIRED=True)
    def test_metrics_endpoint_is_anonymous(self):
        # 造出「已完成初始化」的状态：存在带密码的账号 → TokenAuth 开始校验
        get_user_model().objects.create_user("monitor", password="monitor-pass")

        self.assertEqual(self.client.get("/api/projects/").status_code, 401)
        response = self.client.get(METRICS_PATH)
        self.assertEqual(response.status_code, 200)
        self.assertIn("http_requests_total", response.content.decode("utf-8"))

    def test_only_aggregate_labels(self):
        # 标签里不得出现路径 / 项目 ID（防高基数、防信息泄露）
        self.client.get("/api/health/")
        text = self._get_metrics()
        self.assertNotIn("/api/health", text)
        self.assertNotIn("/api/projects", text)
        self.assertNotIn("path=", text)
        self.assertIn('method="GET"', text)

    def test_rejects_non_get(self):
        response = self.client.post(METRICS_PATH)
        self.assertEqual(response.status_code, 405)
        self.assertIn("GET", response["Allow"])


class MiddlewareUnitTest(TestCase):
    """不依赖 URLconf 的中间件行为单测。"""

    def setUp(self):
        metrics.reset()
        self.factory = RequestFactory()

    def tearDown(self):
        metrics.reset()

    def test_exempts_metrics_path_with_and_without_slash(self):
        mw = MetricsMiddleware(lambda request: HttpResponse("ok"))
        mw(self.factory.get(METRICS_PATH))
        mw(self.factory.get(METRICS_PATH + "/"))
        self.assertEqual(metrics.snapshot()["requests"], {})

    def test_counts_api_prefix_only(self):
        mw = MetricsMiddleware(lambda request: HttpResponse("ok", status=201))
        mw(self.factory.get("/api/projects/"))
        mw(self.factory.get("/healthz"))
        self.assertEqual(metrics.snapshot()["requests"], {("GET", "201"): 1})
