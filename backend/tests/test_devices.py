"""Appium 设备池：注册/租用互斥/释放/过期租约 + run-platform 接入设备池与设备类重试。

Appium 侧用本地假服务（参考 tests/test_appium.py 的 FakeAppium），不依赖真机；
重试用例 mock AppiumDriver.run 返回失败，避免真实超时等待。
"""
import json
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from apps.defects.models import Defect
from apps.executions.appium import AppiumDriver, classify_failure
from apps.executions.devices import (LEASE_SECONDS, health, heartbeat, lease, register,
                                     release)
from apps.executions.models import AppiumDevice, ExecutionResult
from apps.projects.models import Project
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion


class FakeAppium(BaseHTTPRequestHandler):
    """最小 Appium HTTP 假服务：/status 就绪、能建会话、能取 page source。"""
    caps = {}
    sessions = 0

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
        if self.path.endswith("/source"):
            return self._send({"value": "<html>fake</html>"})
        return self._send({"value": None})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/session":
            FakeAppium.caps = body
            FakeAppium.sessions += 1
            return self._send({"value": {"sessionId": "fake-session", "capabilities": {}}})
        return self._send({"value": None})

    def do_DELETE(self):
        return self._send({"value": None})


def _serve(cls):
    server = ThreadingHTTPServer(("127.0.0.1", 0), cls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


DEVICE_FAILURE = {"passed": False,
                  "output": "创建会话失败 HTTP 500: instruments crashed",
                  "exit_code": 1, "engine": "appium-webdriver",
                  "evidence": {"errors": ["创建会话失败 HTTP 500: instruments crashed"]}}


class DevicePoolTest(TestCase):
    """devices.py 的注册 / 租用 / 释放 / 过期租约语义。"""

    def setUp(self):
        self.user = get_user_model().objects.create_user("pool", password="x")
        self.project = Project.objects.create(name="设备池项目", key="POOL", owner=self.user)
        self.url = "http://127.0.0.1:4799"
        self.device = register(self.project, "dev-1", self.url, "android",
                               {"platformName": "Android", "deviceName": "pixel-1"},
                               created_by=self.user)

    def test_register_fields_and_uniqueness(self):
        self.assertEqual(self.device.status, "idle")
        self.assertEqual(self.device.platform, "android")
        self.assertEqual(self.device.capabilities["deviceName"], "pixel-1")
        # 同 (appium_url, name) 重复注册 = 更新元数据，不新增行、不抢正在跑的租约
        again = register(self.project, "dev-1", self.url + "/", "android",
                         {"platformName": "Android", "deviceName": "pixel-1b"})
        self.assertEqual(again.id, self.device.id)
        self.assertEqual(AppiumDevice.objects.count(), 1)
        self.assertEqual(again.capabilities["deviceName"], "pixel-1b")

    def test_register_validation(self):
        with self.assertRaises(ValueError):
            register(self.project, "", self.url, "android")
        with self.assertRaises(ValueError):
            register(self.project, "dev-x", "127.0.0.1:4723", "android")
        with self.assertRaises(ValueError):
            register(self.project, "dev-y", self.url, "")

    def test_lease_mutex_and_release(self):
        first = lease(self.project, "android")
        self.assertIsNotNone(first)
        self.assertEqual(first.id, self.device.id)
        self.assertEqual(first.status, "busy")
        self.assertIsNotNone(first.lease_until)
        remaining = (first.lease_until - timezone.now()).total_seconds()
        self.assertGreater(remaining, LEASE_SECONDS - 30)
        self.assertLessEqual(remaining, LEASE_SECONDS)

        # 互斥：第二个人租不到同一台
        self.assertIsNone(lease(self.project, "android"))

        # 释放后回到空闲池，可再租
        release(first)
        first.refresh_from_db()
        self.assertEqual(first.status, "idle")
        self.assertIsNone(first.lease_until)
        self.assertIsNotNone(first.last_seen)
        self.assertIsNotNone(lease(self.project, "android"))

    def test_expired_lease_is_reusable(self):
        AppiumDevice.objects.filter(id=self.device.id).update(
            status="busy", lease_until=timezone.now() - timedelta(seconds=5))
        taken = lease(self.project, "android")
        self.assertIsNotNone(taken)
        self.assertEqual(taken.status, "busy")
        self.assertGreater(taken.lease_until, timezone.now())

    def test_offline_never_leased(self):
        release(self.device, ok=False)
        self.device.refresh_from_db()
        self.assertEqual(self.device.status, "offline")
        self.assertIsNone(lease(self.project, "android"))

    def test_platform_and_scope_filtering(self):
        self.assertIsNone(lease(self.project, "ios"))
        release(lease(self.project, "android"))
        # 全局设备（project 为空）任何项目都能租到
        gm = register(None, "global-1", self.url, "ios", {"platformName": "iOS"}, created_by=self.user)
        got = lease(self.project, "ios")
        self.assertEqual(got.id, gm.id)
        self.assertIsNone(got.project_id)

    def test_heartbeat_and_health(self):
        heartbeat(self.device)
        self.device.refresh_from_db()
        self.assertIsNotNone(self.device.last_seen)
        ok_flag, reason = health(self.device)
        self.assertFalse(ok_flag)  # 4799 没有服务：明确报不可用，不伪造成健康
        self.assertTrue(reason)

    def test_classify_failure(self):
        self.assertEqual(classify_failure(DEVICE_FAILURE), "device")
        self.assertEqual(classify_failure({"passed": False, "evidence": {"errors": ["Connection refused"]}}), "device")
        self.assertEqual(classify_failure({"passed": False, "output": "Read timed out. (read timeout=30)"}), "device")
        self.assertIsNone(classify_failure({"passed": False, "output": "step1: 未知动作 nope"}))
        self.assertIsNone(classify_failure({"passed": False,
                                           "evidence": {"errors": ["step1: 未找到元素 accessibility id=x"]}}))
        self.assertIsNone(classify_failure({"passed": True}))


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class DeviceApiTest(TestCase):
    """设备端点：GET/POST /api/projects/<id>/devices、heartbeat、release。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server, cls.url = _serve(FakeAppium)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def setUp(self):
        self.user = get_user_model().objects.create_user("api", password="x")
        self.project = Project.objects.create(name="设备 API", key="DAPI", owner=self.user)
        self.client = Client()

    def _register(self, name="api-dev", url=None, platform="android"):
        return self.client.post(f"/api/projects/{self.project.id}/devices",
                                data=json.dumps({"name": name, "appium_url": url or self.url,
                                                 "platform": platform,
                                                 "capabilities": {"platformName": "Android"}}),
                                content_type="application/json")

    def test_register_and_list(self):
        r = self._register()
        self.assertEqual(r.status_code, 201, r.content)
        device_id = r.json()["device"]["id"]
        r = self.client.get(f"/api/projects/{self.project.id}/devices")
        self.assertEqual(r.status_code, 200)
        self.assertEqual([d["id"] for d in r.json()["devices"]], [device_id])
        self.assertEqual(r.json()["lease_seconds"], LEASE_SECONDS)

    def test_register_rejects_bad_payload(self):
        r = self.client.post(f"/api/projects/{self.project.id}/devices",
                             data=json.dumps({"name": "x"}), content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("appium_url", r.json()["error"])

    def test_heartbeat_healthy_and_release(self):
        device_id = self._register().json()["device"]["id"]
        r = self.client.post(f"/api/devices/{device_id}/heartbeat")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["healthy"])
        self.assertIsNotNone(r.json()["device"]["last_seen"])

        # 占用 → release(ok=false) 置 offline
        dev = AppiumDevice.objects.get(id=device_id)
        dev.status = "busy"
        dev.lease_until = timezone.now() + timedelta(seconds=600)
        dev.save()
        r = self.client.post(f"/api/devices/{device_id}/release",
                             data=json.dumps({"ok": False}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["device"]["status"], "offline")
        self.assertIsNone(r.json()["device"]["lease_until"])

    def test_heartbeat_unreachable_marks_offline(self):
        device_id = self._register(url="http://127.0.0.1:1").json()["device"]["id"]
        r = self.client.post(f"/api/devices/{device_id}/heartbeat")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["healthy"])
        self.assertEqual(r.json()["device"]["status"], "offline")

    def test_global_device_visible_in_project_list(self):
        register(None, "shared", self.url, "android", {}, created_by=self.user)
        r = self.client.get(f"/api/projects/{self.project.id}/devices")
        self.assertEqual([d["name"] for d in r.json()["devices"]], ["shared"])


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class RunPlatformPoolTest(TestCase):
    """run-platform 接设备池：409 / 成功执行并释放 / 设备类失败重试 2 次后建单。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server, cls.url = _serve(FakeAppium)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def setUp(self):
        self.user = get_user_model().objects.create_user("run", password="x")
        self.project = Project.objects.create(name="设备池执行", key="DPOOL", owner=self.user)
        self.client = Client()
        FakeAppium.caps = {}
        FakeAppium.sessions = 0

    def _case(self, config, code="TC-D1"):
        case = CaseModel.objects.create(project=self.project, code=code, title="Android · 登录 · 成功",
                                        kind="app", current_version=1, tags=["platform:android"])
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[], test_data=config)
        return case

    def _device(self, name="dev-1", caps=None):
        return register(self.project, name, self.url, "android",
                        caps or {"platformName": "Android", "deviceName": name},
                        created_by=self.user)

    def test_no_idle_device_returns_409(self):
        case = self._case({"platform_run": {"driver": "appium", "platform": "android",
                                            "steps": [{"action": "page_source"}]}})
        r = self.client.post(f"/api/testcases/{case.id}/run-platform",
                             data=json.dumps({"use_pool": True}), content_type="application/json")
        self.assertEqual(r.status_code, 409, r.content)
        self.assertIn("设备池无空闲设备", r.json()["error"])
        self.assertFalse(ExecutionResult.objects.filter(testcase=case).exists())  # 没伪造执行

    def test_use_pool_runs_on_device_and_releases(self):
        device = self._device("pool-pixel")
        case = self._case({"platform_run": {"driver": "appium", "platform": "android",
                                            "steps": [{"action": "page_source"}]}})
        r = self.client.post(f"/api/testcases/{case.id}/run-platform",
                             data=json.dumps({"use_pool": True}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        self.assertEqual(body["status"], "passed", body.get("output"))
        self.assertEqual(body["engine"], "appium-webdriver")
        self.assertEqual(body["device_id"], device.id)
        self.assertEqual(body["device_name"], "pool-pixel")
        self.assertEqual(body["retry_count"], 0)
        # 设备 capabilities 合并进执行（Appium 收到的 caps 里有设备身份）
        self.assertIn("pool-pixel", json.dumps(FakeAppium.caps, ensure_ascii=False))
        # 执行结束设备回到空闲池
        device.refresh_from_db()
        self.assertEqual(device.status, "idle")
        self.assertIsNone(device.lease_until)
        result = ExecutionResult.objects.filter(testcase=case).latest("id")
        self.assertEqual(result.status, "passed")
        self.assertEqual(result.evidence["device_id"], device.id)
        self.assertEqual(result.evidence["device_name"], "pool-pixel")
        self.assertEqual(result.evidence["retry_count"], 0)

    def test_use_pool_from_config(self):
        self._device("cfg-dev")
        case = self._case({"platform_run": {"driver": "appium", "platform": "android",
                                            "use_pool": True,
                                            "steps": [{"action": "page_source"}]}})
        r = self.client.post(f"/api/testcases/{case.id}/run-platform",
                             data=json.dumps({}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["status"], "passed")
        self.assertEqual(r.json()["device_name"], "cfg-dev")

    def test_device_unreachable_409_and_device_offline(self):
        device = register(self.project, "dead", "http://127.0.0.1:1", "android", {},
                          created_by=self.user)
        case = self._case({"platform_run": {"driver": "appium", "platform": "android",
                                            "steps": [{"action": "page_source"}]}})
        r = self.client.post(f"/api/testcases/{case.id}/run-platform",
                             data=json.dumps({"use_pool": True}), content_type="application/json")
        self.assertEqual(r.status_code, 409, r.content)
        self.assertIn("Appium 不可用", r.json()["error"])
        device.refresh_from_db()
        self.assertEqual(device.status, "offline")

    def test_device_failure_retries_twice_then_defect(self):
        self._device("dev-1")
        case = self._case({"platform_run": {"driver": "appium", "platform": "android",
                                            "steps": [{"action": "page_source"}]}})
        with mock.patch.object(AppiumDriver, "run", return_value=dict(DEVICE_FAILURE)) as run:
            r = self.client.post(f"/api/testcases/{case.id}/run-platform",
                                 data=json.dumps({"use_pool": True}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        self.assertEqual(run.call_count, 3)  # 首次 + 重试 2 次
        self.assertEqual(body["status"], "failed")
        self.assertEqual(body["retry_count"], 2)
        self.assertEqual(body["attempts"], 3)
        self.assertIn("defect", body)
        result = ExecutionResult.objects.filter(testcase=case).latest("id")
        self.assertEqual(result.evidence["retry_count"], 2)
        self.assertEqual(result.evidence["device_name"], "dev-1")
        self.assertEqual(result.attribution.get("category"), "device")
        self.assertTrue(Defect.objects.filter(project=self.project).exists())
        # 最终仍失败：设备下线，不再派活
        self.assertEqual(AppiumDevice.objects.get(id=body["device_id"]).status, "offline")

    def test_device_failure_switches_to_spare_device(self):
        d1 = self._device("dev-1")
        d2 = self._device("dev-2")
        case = self._case({"platform_run": {"driver": "appium", "platform": "android",
                                            "steps": [{"action": "page_source"}]}})
        calls = []

        def fake_run(case_obj, config, run_id):
            calls.append(config.get("appium_url"))
            return dict(DEVICE_FAILURE) if len(calls) == 1 else {
                "passed": True, "output": "ok", "exit_code": 0, "engine": "appium-webdriver",
                "evidence": {}}

        with mock.patch.object(AppiumDriver, "run", side_effect=fake_run):
            r = self.client.post(f"/api/testcases/{case.id}/run-platform",
                                 data=json.dumps({"use_pool": True}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["status"], "passed")
        self.assertEqual(r.json()["retry_count"], 1)
        self.assertEqual(r.json()["device_id"], d2.id)
        self.assertEqual(len(calls), 2)
        self.assertEqual(AppiumDevice.objects.get(id=d1.id).status, "offline")

    def test_non_device_failure_not_retried(self):
        device = self._device("dev-1")
        case = self._case({"platform_run": {"driver": "appium", "platform": "android",
                                            "steps": [{"action": "nope"}]}})
        with mock.patch.object(AppiumDriver, "run",
                               return_value={"passed": False, "output": "step1: 未知动作 nope",
                                             "exit_code": 1, "engine": "appium-webdriver",
                                             "evidence": {"errors": ["step1: 未知动作 nope"]}}) as run:
            r = self.client.post(f"/api/testcases/{case.id}/run-platform",
                                 data=json.dumps({"use_pool": True}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(run.call_count, 1)  # 断言类失败不重试
        self.assertEqual(r.json()["retry_count"], 0)
        device.refresh_from_db()
        self.assertEqual(device.status, "idle")  # 设备没坏，回池子
