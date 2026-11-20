"""移动端元素库：page_source 解析、落库去重、采集端点、Appium 采集挂接。

全部用离线 XML / 假 Appium 服务，不依赖真实设备。
"""
import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.elements.models import PageObject, UiElement
from apps.elements.mobile import (MobileSourceError, capture_mobile_source,
                                  parse_mobile_source)
from apps.executions.appium import AppiumDriver
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion


ANDROID_XML = """<?xml version="1.0" encoding="UTF-8"?>
<hierarchy rotation="0">
  <node index="0" text="" resource-id="" class="android.widget.FrameLayout" package="com.demo.app"
        content-desc="" clickable="false" enabled="true" focused="false" scrollable="false"
        bounds="[0,0][1080,1920]">
    <node index="0" text="登录" resource-id="com.demo.app:id/login_btn" class="android.widget.Button"
          package="com.demo.app" content-desc="登录按钮" clickable="true" enabled="true"
          bounds="[100,500][600,700]">
      <node index="0" text="登录" resource-id="" class="android.widget.TextView" package="com.demo.app"
            content-desc="" clickable="false" enabled="true" bounds="[120,520][580,680]"/>
    </node>
    <node index="1" text="" resource-id="" class="android.widget.EditText" package="com.demo.app"
          content-desc="用户名输入框" clickable="true" enabled="false" bounds="[100,200][600,300]"/>
    <node index="2" text="12:30" resource-id="com.android.systemui:id/clock"
          class="android.widget.TextView" package="com.android.systemui" content-desc=""
          clickable="false" enabled="true" bounds="[0,0][1080,80]"/>
  </node>
</hierarchy>
"""

IOS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<AppiumAUT>
  <XCUIElementTypeApplication type="XCUIElementTypeApplication" name="Demo" label="Demo App"
       enabled="true" visible="true" x="0" y="0" width="390" height="844">
    <XCUIElementTypeButton type="XCUIElementTypeButton" name="login" label="登录"
         enabled="true" visible="true" x="20" y="300" width="350" height="44"/>
    <XCUIElementTypeTextField type="XCUIElementTypeTextField" name="username" label="用户名"
         value="请输入用户名" enabled="true" visible="true" x="20" y="200" width="350" height="40"/>
    <XCUIElementTypeStatusBar type="XCUIElementTypeStatusBar" name="StatusBar" label="StatusBar"
         enabled="true" visible="true" x="0" y="0" width="390" height="44">
      <XCUIElementTypeStaticText type="XCUIElementTypeStaticText" name="9:41" label="9:41"
           enabled="true" visible="true" x="20" y="10" width="60" height="20"/>
    </XCUIElementTypeStatusBar>
    <XCUIElementTypeOther type="XCUIElementTypeOther" enabled="true" visible="true"
         x="0" y="600" width="390" height="100"/>
  </XCUIElementTypeApplication>
</AppiumAUT>
"""


def _by_type(parsed, type_name):
    for el in parsed["elements"]:
        if el["type"] == type_name:
            return el
    raise AssertionError(f"未解析到 {type_name}，实际 {[e['type'] for e in parsed['elements']]}")


class ParseAndroidTest(TestCase):
    def test_extracts_elements_and_bounds(self):
        parsed = parse_mobile_source(ANDROID_XML, "android")
        self.assertEqual(parsed["platform"], "android")
        self.assertEqual(parsed["count"], 3)
        self.assertEqual(parsed["skipped"]["system"], 1)   # 状态栏节点被跳过
        self.assertEqual(parsed["skipped"]["empty"], 1)    # 只带 class 的容器被过滤

        btn = _by_type(parsed, "android.widget.Button")
        self.assertEqual(btn["name"], "登录")
        self.assertEqual(btn["text"], "登录")
        self.assertEqual(btn["resource_id"], "com.demo.app:id/login_btn")
        self.assertEqual(btn["accessibility_id"], "登录按钮")
        self.assertEqual(btn["box"], {"x": 100, "y": 500, "w": 500, "h": 200})
        self.assertEqual(btn["bounds"], "[100,500][600,700]")
        self.assertTrue(btn["enabled"])
        self.assertTrue(btn["visible"])
        self.assertTrue(btn["clickable"])

    def test_android_selector_priority(self):
        parsed = parse_mobile_source(ANDROID_XML, "android")
        btn = _by_type(parsed, "android.widget.Button")
        strategies = [c["strategy"] for c in btn["locators"]]
        self.assertEqual(strategies[:4], ["id", "text", "accessibility id", "class name"])
        self.assertEqual(btn["locators"][0],
                         {"strategy": "id", "value": "com.demo.app:id/login_btn", "score": 95})
        self.assertEqual(btn["locators"][1]["value"], "登录")
        self.assertEqual(btn["locators"][2]["value"], "登录按钮")
        self.assertTrue(btn["locators"][-1]["value"].startswith(
            "//hierarchy/android.widget.FrameLayout[1]/android.widget.Button[1]"))

        edit = _by_type(parsed, "android.widget.EditText")
        self.assertEqual(edit["locators"][0],
                         {"strategy": "accessibility id", "value": "用户名输入框", "score": 80})
        self.assertFalse(edit["enabled"])

    def test_element_without_identifier_is_dropped(self):
        parsed = parse_mobile_source(ANDROID_XML, "android")
        self.assertNotIn("android.widget.FrameLayout", [e["type"] for e in parsed["elements"]])
        self.assertNotIn("com.android.systemui:id/clock",
                         [e["resource_id"] for e in parsed["elements"]])


class ParseIosTest(TestCase):
    def test_extracts_elements_and_box(self):
        parsed = parse_mobile_source(IOS_XML, "ios")
        self.assertEqual(parsed["platform"], "ios")
        self.assertEqual(parsed["count"], 3)               # App + Button + TextField
        self.assertEqual(parsed["skipped"]["system"], 1)   # 状态栏整棵子树
        self.assertEqual(parsed["skipped"]["empty"], 1)    # 无 name/label 的 Other

        btn = _by_type(parsed, "XCUIElementTypeButton")
        self.assertEqual(btn["resource_id"], "")            # iOS 用 name 作 accessibility id
        self.assertEqual(btn["accessibility_id"], "login")
        self.assertEqual(btn["label"], "登录")
        self.assertEqual(btn["box"], {"x": 20, "y": 300, "w": 350, "h": 44})
        self.assertTrue(btn["visible"])

        field = _by_type(parsed, "XCUIElementTypeTextField")
        self.assertEqual(field["accessibility_id"], "username")
        self.assertEqual(field["label"], "用户名")
        self.assertEqual(field["value"], "请输入用户名")

    def test_ios_selector_priority(self):
        parsed = parse_mobile_source(IOS_XML, "ios")
        btn = _by_type(parsed, "XCUIElementTypeButton")
        self.assertEqual(btn["locators"][0],
                         {"strategy": "accessibility id", "value": "login", "score": 95})
        self.assertEqual(btn["locators"][1]["strategy"], "xpath")
        self.assertEqual(btn["locators"][1]["value"], '//XCUIElementTypeButton[@label="登录"]')
        self.assertEqual(btn["locators"][2],
                         {"strategy": "class name", "value": "XCUIElementTypeButton", "score": 60})
        self.assertTrue(btn["locators"][-1]["value"].startswith(
            "//AppiumAUT/XCUIElementTypeApplication[1]/XCUIElementTypeButton[1]"))

    def test_platform_mismatch_and_bad_xml(self):
        with self.assertRaises(MobileSourceError):
            parse_mobile_source(IOS_XML, "android")
        with self.assertRaises(MobileSourceError):
            parse_mobile_source(ANDROID_XML, "ios")
        with self.assertRaises(MobileSourceError):
            parse_mobile_source("<hierarchy><node", "android")
        with self.assertRaises(MobileSourceError):
            parse_mobile_source(ANDROID_XML, "windows")


class CaptureStorageTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("mob", password="x")
        self.project = Project.objects.create(name="移动端项目", key="MOB", owner=self.user)

    def test_capture_creates_page_and_dedupes_by_selector(self):
        first = capture_mobile_source(self.project, ANDROID_XML, "android", page_name="登录页")
        self.assertTrue(first["created"])
        self.assertEqual(first["elements"], 3)
        page = PageObject.objects.get(id=first["page_id"])
        self.assertEqual(page.platform, "android")
        self.assertEqual(page.source, "appium")
        self.assertEqual(page.name, "登录页")
        self.assertEqual(page.url_template, "mobile://android/%E7%99%BB%E5%BD%95%E9%A1%B5")
        self.assertEqual(page.elements.count(), 3)

        second = capture_mobile_source(self.project, ANDROID_XML, "android", page_name="登录页")
        self.assertFalse(second["created"])
        self.assertEqual(second["page_id"], first["page_id"])
        self.assertEqual(PageObject.objects.filter(project=self.project).count(), 1)
        self.assertEqual(UiElement.objects.filter(page_object=page).count(), 3)
        el = UiElement.objects.get(page_object=page, fingerprint__isnull=False,
                                  locators__0__strategy="id")
        self.assertEqual(el.source, "appium")
        self.assertEqual(el.locators[0]["strategy"], "id")
        self.assertEqual(el.box["w"], 500)

    def test_ios_page_kept_separate_from_browser_pages(self):
        capture_mobile_source(self.project, IOS_XML, "ios", page_name="登录页")
        page = PageObject.objects.get(project=self.project)
        self.assertEqual(page.platform, "ios")
        self.assertEqual(page.elements.count(), 3)
        # 默认页名回落到平台
        other = capture_mobile_source(self.project, ANDROID_XML, "android")
        self.assertEqual(other["page_name"], "android")
        self.assertEqual(PageObject.objects.filter(project=self.project).count(), 2)


class FakeMobileAppium(BaseHTTPRequestHandler):
    source = ANDROID_XML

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
            return self._send({"value": {"ready": True}})
        if self.path.endswith("/source"):
            return self._send({"value": FakeMobileAppium.source})
        return self._send({"value": None})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length or 0)
        if self.path == "/session":
            return self._send({"value": {"sessionId": "fake-mobile", "capabilities": {}}})
        return self._send({"value": None})

    def do_DELETE(self):
        return self._send({"value": None})


class AppiumCaptureTest(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeMobileAppium)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def setUp(self):
        FakeMobileAppium.source = ANDROID_XML
        self.user = get_user_model().objects.create_user("mobapp", password="x")
        self.project = Project.objects.create(name="App 项目", key="MOBA", owner=self.user)
        self.case = CaseModel.objects.create(project=self.project, code="TC-M1", title="移动端登录",
                                             kind="app", current_version=1,
                                             tags=["platform:android"])
        TestCaseVersion.objects.create(testcase=self.case, version_no=1, steps=[], test_data={})
        self.url = f"http://127.0.0.1:{self.port}"

    def _run(self, **extra):
        config = {"driver": "appium", "appium_url": self.url, "platform": "android",
                  "capabilities": {"platformName": "Android", "deviceName": "fake"},
                  "steps": [{"action": "screenshot"}], **extra}
        with tempfile.TemporaryDirectory() as tmp:
            with self.settings(MEDIA_ROOT=tmp):
                return AppiumDriver().run(self.case, config, run_id=9)

    def test_capture_only_when_explicitly_enabled(self):
        out = self._run()
        self.assertTrue(out["passed"], out["output"])
        self.assertNotIn("elements", out["evidence"])
        self.assertEqual(UiElement.objects.count(), 0)

    def test_capture_writes_elements_after_success(self):
        out = self._run(capture_elements=True, page_name="登录页")
        self.assertTrue(out["passed"], out["output"])
        self.assertEqual(out["evidence"]["elements_error"], "")
        self.assertEqual(out["evidence"]["elements"]["elements"], 3)
        page = PageObject.objects.get(project=self.project)
        self.assertEqual(page.platform, "android")
        self.assertEqual(page.elements.count(), 3)

    def test_capture_failure_does_not_fail_run(self):
        FakeMobileAppium.source = "<html>not a mobile source</html>"
        out = self._run(capture_elements=True)
        self.assertTrue(out["passed"], out["output"])
        self.assertIsNone(out["evidence"]["elements"])
        self.assertTrue(out["evidence"]["elements_error"])
        self.assertEqual(UiElement.objects.count(), 0)


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class MobileEndpointTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("mobapi", password="x")
        self.project = Project.objects.create(name="端点项目", key="MOBE", owner=self.user)
        self.client = Client()
        self.base = f"/api/projects/{self.project.id}/elements/mobile"

    def test_post_capture_then_get_list(self):
        r = self.client.post(self.base, data=json.dumps(
            {"platform": "android", "page_name": "登录页", "xml": ANDROID_XML}),
            content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        body = r.json()
        self.assertEqual(body["platform"], "android")
        self.assertEqual(body["elements"], 3)

        r = self.client.get(self.base)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["total_pages"], 1)
        self.assertEqual(body["total_elements"], 3)
        page = body["pages"][0]
        self.assertEqual(page["platform"], "android")
        self.assertEqual(page["count"], 3)
        locators = page["elements"][0]["locators"]
        self.assertIn("strategy", locators[0])
        self.assertIn("score", locators[0])

    def test_post_invalid_xml_400(self):
        r = self.client.post(self.base, data=json.dumps(
            {"platform": "android", "xml": "<hierarchy><node"}), content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("XML", r.json()["error"])

    def test_post_missing_xml_and_bad_platform_400(self):
        r = self.client.post(self.base, data=json.dumps({"platform": "android"}),
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)
        r = self.client.post(self.base, data=json.dumps(
            {"platform": "windows", "xml": ANDROID_XML}), content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("不支持的移动平台", r.json()["error"])

    def test_mobile_pages_not_in_web_element_list(self):
        capture_mobile_source(self.project, ANDROID_XML, "android", page_name="登录页")
        body = self.client.get(f"/api/projects/{self.project.id}/elements/").json()
        self.assertEqual(body["pages"], [])
        self.assertEqual(body["elements"], [])
