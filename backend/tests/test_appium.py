"""Appium 驱动：用假 Appium HTTP 服务验证协议、路由与证据。"""
import base64
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion
from apps.executions.appium import AppiumDriver, adapt_locator
from apps.defects.models import Defect


class FakeAppium(BaseHTTPRequestHandler):
    caps = {}
    actions = {}
    element_requests = []
    keycodes = []
    activated = []
    current_package = "com.demo.app"
    deleted = {"value": False}

    def log_message(self, *args):
        pass

    def _send(self, obj, code=200):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/status":
            return self._send({"value": {"ready": True, "build": "fake"}})
        if self.path.endswith("/screenshot"):
            png = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
            return self._send({"value": png})
        if self.path.endswith("/appium/device/current_package"):
            return self._send({"value": FakeAppium.current_package})
        if "/element/" in self.path and self.path.endswith("/text"):
            return self._send({"value": "Hello World"})
        if self.path.endswith("/source"):
            return self._send({"value": "<html>fake</html>"})
        return self._send({"value": None})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path.endswith("/actions"):
            FakeAppium.actions = body
            return self._send({"value": None})
        if self.path == "/session":
            FakeAppium.caps = body
            return self._send({"value": {"sessionId": "fake-session", "capabilities": {}}})
        if self.path.endswith("/appium/device/press_keycode"):
            FakeAppium.keycodes.append(body.get("keycode"))
            return self._send({"value": None})
        if self.path.endswith("/appium/device/activate_app"):
            FakeAppium.activated.append(body.get("appId"))
            return self._send({"value": None})
        if self.path.endswith("/element"):
            FakeAppium.element_requests.append(body)
            return self._send({"value": {"element-6066-11e4-a52e-4f735466cecf": "e1"}})
        return self._send({"value": None})

    def do_DELETE(self):
        if "/session/" in self.path:
            FakeAppium.deleted["value"] = True
            return self._send({"value": None})
        return self._send({"value": None}, 404)


class AppiumTest(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeAppium)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def setUp(self):
        self.user = get_user_model().objects.create_user("apm", password="x")
        self.project = Project.objects.create(name="Appium 项目", key="APM", owner=self.user)
        self.url = f"http://127.0.0.1:{self.port}"
        FakeAppium.deleted["value"] = False
        FakeAppium.element_requests = []
        FakeAppium.keycodes = []
        FakeAppium.activated = []
        FakeAppium.current_package = "com.demo.app"

    def _case(self, **kw):
        case = CaseModel.objects.create(project=self.project, code=kw.pop("code", "TC-A1"),
                                        title="Android · 登录 · 成功", kind="app",
                                        current_version=1, tags=["platform:android"])
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[], test_data=kw)
        return case

    def test_gesture_actions(self):
        driver = AppiumDriver()
        out = driver.run(self._case(), {
            "driver": "appium", "appium_url": self.url, "platform": "android",
            "steps": [
                {"action": "tap", "x": 10, "y": 20},
                {"action": "long_press", "x": 30, "y": 40, "duration": 900},
                {"action": "swipe", "x1": 1, "y1": 2, "x2": 100, "y2": 200, "duration": 400},
            ]}, run_id=2)
        self.assertTrue(out["passed"], out["output"])
        actions = FakeAppium.actions["actions"][0]["actions"]
        self.assertEqual(actions[0]["type"], "pointerMove")
        self.assertEqual(actions[-1]["type"], "pointerUp")
        self.assertGreaterEqual(len(actions), 4)

    def test_driver_run_and_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.settings(MEDIA_ROOT=tmp):
                driver = AppiumDriver()
                out = driver.run(self._case(), {
                    "driver": "appium", "appium_url": self.url, "platform": "android",
                    "capabilities": {"platformName": "Android", "deviceName": "fake"},
                    "steps": [
                        {"action": "find_text_contains", "using": "accessibility id", "value": "label",
                         "expect": "Hello"},
                        {"action": "screenshot"},
                    ]}, run_id=1)
                self.assertTrue(out["passed"], out["output"])
                self.assertEqual(out["engine"], "appium-webdriver")
                self.assertTrue(out["evidence"]["screenshots"])
                self.assertTrue(os.path.isfile(out["evidence"]["screenshots"][0]))
                self.assertIn("Android", json.dumps(FakeAppium.caps))
                self.assertTrue(FakeAppium.deleted["value"])

    def test_text_locator_is_adapted_for_uiautomator2(self):
        out = AppiumDriver().run(self._case(), {
            "driver": "appium", "appium_url": self.url, "platform": "android",
            "steps": [{"action": "find_click", "using": "text", "value": "大歌词"}],
        }, run_id=3)
        self.assertTrue(out["passed"], out["output"])
        self.assertTrue(FakeAppium.element_requests)
        sent = FakeAppium.element_requests[0]
        self.assertEqual(sent["using"], "-android uiautomator")
        self.assertIn('UiSelector().text("大歌词")', sent["value"])

    def test_adapt_locator_keeps_supported_strategies(self):
        self.assertEqual(adapt_locator("android", "id", "com.demo:id/a"),
                         ("id", "com.demo:id/a"))
        self.assertEqual(adapt_locator("android", "accessibility id", "登录"),
                         ("accessibility id", "登录"))
        self.assertEqual(adapt_locator("android", "class name", "android.widget.Button"),
                         ("class name", "android.widget.Button"))
        self.assertEqual(adapt_locator("android", "text contains", "播放")[0],
                         "-android uiautomator")

    def test_press_key_activate_app_and_foreground_assertion(self):
        out = AppiumDriver().run(self._case(), {
            "driver": "appium", "appium_url": self.url, "platform": "android",
            "capabilities": {"appPackage": "com.demo.app"},
            "steps": [
                {"action": "clear_app_data", "package": "com.demo.app"},
                {"action": "press_key", "key": "home"},
                {"action": "activate_app"},
                {"action": "assert_foreground", "package": "com.demo.app"},
            ],
        }, run_id=4)
        self.assertTrue(out["passed"], out["output"])
        self.assertEqual(FakeAppium.keycodes, [3])
        self.assertEqual(FakeAppium.activated, ["com.demo.app"])

    def test_background_assertion_uses_session_app_package(self):
        FakeAppium.current_package = "com.google.android.apps.nexuslauncher"
        out = AppiumDriver().run(self._case(), {
            "driver": "appium", "appium_url": self.url, "platform": "android",
            "capabilities": {"appPackage": "com.demo.app"},
            "steps": [{"action": "assert_background"}],
        }, run_id=6)
        self.assertTrue(out["passed"], out["output"])

    def test_foreground_assertion_fails_on_wrong_package(self):
        out = AppiumDriver().run(self._case(), {
            "driver": "appium", "appium_url": self.url, "platform": "android",
            "steps": [{"action": "assert_foreground", "package": "com.other.app"}],
        }, run_id=5)
        self.assertFalse(out["passed"])
        self.assertIn("com.demo.app", out["output"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_run_platform_routes_appium(self):
        case = self._case(platform_run={
            "driver": "appium", "appium_url": self.url, "platform": "android",
            "steps": [{"action": "screenshot"}], "capabilities": {"platformName": "Android"}})
        r = Client().post(f"/api/testcases/{case.id}/run-platform",
                          data=json.dumps({}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["engine"], "appium-webdriver")
        self.assertEqual(r.json()["status"], "passed")

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_run_platform_infers_android_for_app_case_without_platform_tag(self):
        case = CaseModel.objects.create(project=self.project, code="TC-A2", title="车机 App 冷启动",
                                        kind="app", current_version=1, tags=["app", "Android-App"])
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[], test_data={
            "platform_run": {"driver": "appium", "appium_url": self.url, "platform": "android",
                             "steps": [{"action": "screenshot"}]}})
        r = Client().post(f"/api/testcases/{case.id}/run-platform",
                          data=json.dumps({}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["status"], "passed")

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_appium_unreachable_409(self):
        case = self._case(platform_run={"driver": "appium", "appium_url": "http://127.0.0.1:1",
                                        "steps": [{"action": "screenshot"}]})
        r = Client().post(f"/api/testcases/{case.id}/run-platform",
                          data=json.dumps({}), content_type="application/json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("Appium 不可用", r.json()["error"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_unknown_action_fails_and_creates_defect(self):
        case = self._case(platform_run={"driver": "appium", "appium_url": self.url,
                                        "platform": "android", "steps": [{"action": "nope"}]})
        r = Client().post(f"/api/testcases/{case.id}/run-platform",
                          data=json.dumps({}), content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "failed")
        self.assertTrue(Defect.objects.filter(project=self.project).exists())
