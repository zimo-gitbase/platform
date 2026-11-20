"""阶段 6：平台驱动（macOS 真实执行、其他平台明确不可用）。"""
import json
import os
import shutil
import sys
import tempfile
import unittest

from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion
from apps.projects.platforms import requirement_platforms
from apps.executions.drivers import status, driver_for, available_platforms


class DriverRegistryTest(TestCase):
    def test_macos_available_on_darwin(self):
        rows = {r["platform"]: r for r in status()}
        if sys.platform == "darwin" and shutil.which("osascript"):
            self.assertTrue(rows["macos"]["available"])
        else:
            self.assertFalse(rows["macos"]["available"])
        self.assertFalse(rows["windows"]["available"])

    def test_platform_keywords(self):
        self.assertIn("macos", requirement_platforms("macOS 客户端安装后首次启动"))
        self.assertIn("windows", requirement_platforms("Windows 桌面版升级"))
        self.assertIn("pad", requirement_platforms("iPad 横屏布局"))
        self.assertIn("android", requirement_platforms("安卓 APK 安装"))

    def test_missing_platform_driver_status(self):
        self.assertIn("macos", {r["platform"] for r in status()})
        for p in ("windows", "android", "ios"):
            d = driver_for(p)
            self.assertIsNotNone(d)


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("osascript"), "need macOS osascript")
class MacOSDriverLiveTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("drv", password="x")
        self.project = Project.objects.create(name="驱动项目", key="DRV", owner=self.user)
        self.case = CaseModel.objects.create(project=self.project, code="TC-D1", title="macOS · 脚本 · 成功",
                                             kind="app", current_version=1, tags=["platform:macos"])
        TestCaseVersion.objects.create(
            testcase=self.case, version_no=1, steps=[{"action": "osascript", "expected": "4"}],
            test_data={"platform_run": {"steps": [
                {"action": "applescript", "script": "return 2+2", "expect_contains": "4"}]}})

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_run_platform_macos(self):
        r = Client().post(f"/api/testcases/{self.case.id}/run-platform",
                          data=json.dumps({}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()
        self.assertEqual(data["status"], "passed")
        self.assertEqual(data["engine"], "macos-applescript")
        self.assertIn("4", data["output"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_missing_config_409(self):
        case = CaseModel.objects.create(project=self.project, code="TC-D2", title="macOS · 无配置",
                                        kind="app", current_version=1, tags=["platform:macos"])
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[])
        r = Client().post(f"/api/testcases/{case.id}/run-platform",
                          data=json.dumps({}), content_type="application/json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("platform_run", r.json()["error"])


class UnsupportedPlatformTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("drv2", password="x")
        self.project = Project.objects.create(name="驱动项目2", key="DRV2", owner=self.user)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_windows_409_on_mac(self):
        case = CaseModel.objects.create(project=self.project, code="TC-W1", title="Windows · 安装 · 成功",
                                        kind="app", current_version=1, tags=["platform:windows"])
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[],
                                       test_data={"platform_run": {"steps": [{"action": "sleep", "seconds": 0}]}})
        r = Client().post(f"/api/testcases/{case.id}/run-platform",
                          data=json.dumps({}), content_type="application/json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("不可用", r.json()["error"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_capabilities_shows_driver_reason(self):
        r = Client().get(f"/api/projects/{self.project.id}/execution-capabilities")
        data = r.json()
        rows = {d["platform"]: d for d in data["drivers"]}
        self.assertIn("macos", rows)
        self.assertIn("reason", rows["windows"])
