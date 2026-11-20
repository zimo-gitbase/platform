"""结构化日志（概念图纸 §2.4 缺口 17 生产化）。

覆盖点：
1. ``JsonFormatter`` 输出**合法 JSON**，含 ts / level / logger / message；
2. 上下文有 request_id 时 JSON 带 request_id，没有时该键不出现；
3. 异常日志带 exc_info（traceback 含异常类型与消息）；
4. 敏感值打码：message 里的 ``password=xxx`` 与 extra 里的 ``password`` 键都不落原文；
5. ``RequestIdMiddleware``：透传合法 X-Request-ID、缺失时生成、非法头重新生成、响应头回写；
6. 请求内日志携带同一个 request_id；请求结束后上下文清理干净（不会串到下一个请求）。
"""
import json
import logging
import sys

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase

from apps.core.logging import (
    REQUEST_ID_HEADER,
    JsonFormatter,
    get_request_id,
    normalize_request_id,
    reset_request_id,
    scrub,
    set_request_id,
)
from apps.core.middleware import RequestIdMiddleware


def _record(message="hello", level=logging.INFO, exc_info=None, **extra):
    """造一个 LogRecord（不经过 handler，直接喂 formatter）。"""
    record = logging.LogRecord("platform.test", level, __file__, 10, message, None, exc_info)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def _payload(record):
    return json.loads(JsonFormatter().format(record))


class JsonFormatterTest(SimpleTestCase):
    """formatter 只依赖 LogRecord 与 contextvar，不碰数据库。"""

    def setUp(self):
        self._token = set_request_id(None)

    def tearDown(self):
        reset_request_id(self._token)

    def test_output_is_valid_single_line_json_with_core_fields(self):
        out = JsonFormatter().format(_record("抓取任务已入库", level=logging.INFO))
        self.assertNotIn("\n", out)  # 单行，容器日志按行采集才不会断
        payload = json.loads(out)
        for field in ("ts", "level", "logger", "message"):
            self.assertIn(field, payload)
        self.assertEqual(payload["level"], "INFO")
        self.assertEqual(payload["logger"], "platform.test")
        self.assertEqual(payload["message"], "抓取任务已入库")
        self.assertTrue(payload["ts"].endswith("Z"))  # ISO8601 UTC

    def test_request_id_included_when_context_has_it(self):
        set_request_id("abc-123")
        self.assertEqual(_payload(_record())["request_id"], "abc-123")

    def test_request_id_absent_when_no_context(self):
        self.assertNotIn("request_id", _payload(_record()))

    def test_exception_records_traceback(self):
        try:
            raise ValueError("数据库连接串错误")
        except ValueError:
            record = _record("执行失败", level=logging.ERROR, exc_info=sys.exc_info())
        payload = _payload(record)
        self.assertIn("exc_info", payload)
        self.assertIn("Traceback", payload["exc_info"])
        self.assertIn("ValueError", payload["exc_info"])
        self.assertIn("数据库连接串错误", payload["exc_info"])

    def test_passwords_never_logged(self):
        record = _record("登录 password=hunter2 token: abcdef", password="hunter2", user="bob")
        payload = _payload(record)
        self.assertNotIn("hunter2", payload["message"])
        self.assertNotIn("abcdef", payload["message"])
        self.assertEqual(payload["password"], "***")  # 敏感键整值打码
        self.assertEqual(payload["user"], "bob")      # 普通 extra 原样保留
        self.assertNotIn("hunter2", json.dumps(payload, ensure_ascii=False))

    def test_scrub_leaves_ordinary_text_alone(self):
        self.assertEqual(scrub("项目 platform 执行完成"), "项目 platform 执行完成")
        self.assertEqual(scrub("token expired"), "token expired")  # 没有 = / : 的值不动

    def test_extra_unserializable_value_does_not_break_logging(self):
        payload = _payload(_record("obj", obj=object()))
        self.assertIn("obj", payload)  # 兜底转字符串，绝不因为 extra 让日志调用抛异常


class RequestIdMiddlewareTest(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def _call(self, responder, **headers):
        middleware = RequestIdMiddleware(lambda request: responder(request))
        request = self.factory.get("/api/health/", **headers)
        return request, middleware(request)

    def test_generates_id_when_header_missing(self):
        _, response = self._call(lambda r: HttpResponse("ok"))
        rid = response[REQUEST_ID_HEADER]
        self.assertTrue(rid)
        self.assertIsNotNone(normalize_request_id(rid))  # 生成值也必须合法
        self.assertEqual(len(rid), 32)

    def test_passes_through_valid_header(self):
        _, response = self._call(lambda r: HttpResponse("ok"), HTTP_X_REQUEST_ID="trace-abc.1")
        self.assertEqual(response[REQUEST_ID_HEADER], "trace-abc.1")

    def test_invalid_header_is_regenerated(self):
        _, response = self._call(lambda r: HttpResponse("ok"), HTTP_X_REQUEST_ID="x" * 200)
        rid = response[REQUEST_ID_HEADER]
        self.assertNotEqual(rid, "x" * 200)
        self.assertEqual(len(rid), 32)

    def test_request_sees_request_id_attribute(self):
        seen = {}

        def responder(request):
            seen["attr"] = getattr(request, "request_id", None)
            seen["ctx"] = get_request_id()
            return HttpResponse("ok")

        _, response = self._call(responder, HTTP_X_REQUEST_ID="trace-xyz")
        self.assertEqual(seen["attr"], "trace-xyz")
        self.assertEqual(seen["ctx"], "trace-xyz")
        self.assertEqual(response[REQUEST_ID_HEADER], "trace-xyz")

    def test_logs_inside_request_carry_request_id(self):
        captured = []

        class _Grab(logging.Handler):
            def emit(self, record):
                captured.append(json.loads(JsonFormatter().format(record)))

        handler = _Grab()
        logger = logging.getLogger("platform.middleware.test")
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False  # 别让测试日志冒到 root 污染输出
        try:
            def responder(request):
                logger.info("处理中")
                return HttpResponse("ok")

            _, response = self._call(responder, HTTP_X_REQUEST_ID="trace-log")
        finally:
            logger.removeHandler(handler)
            logger.propagate = True

        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["request_id"], "trace-log")
        self.assertEqual(captured[0]["request_id"], response[REQUEST_ID_HEADER])

    def test_context_cleared_after_request(self):
        self._call(lambda r: HttpResponse("ok"), HTTP_X_REQUEST_ID="trace-clean")
        self.assertIsNone(get_request_id())

    def test_context_cleared_even_when_view_raises(self):
        def responder(request):
            raise RuntimeError("boom")

        middleware = RequestIdMiddleware(lambda request: responder(request))
        request = self.factory.get("/api/health/", HTTP_X_REQUEST_ID="trace-err")
        with self.assertRaises(RuntimeError):
            middleware(request)
        self.assertIsNone(get_request_id())
