"""环境自检：缺什么/怎么装/复检。"""
import sys
from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.executions.envcheck import check_all


class EnvCheckTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("env", password="x")
        self.project = Project.objects.create(name="环境项目", key="ENV", owner=self.user)

    def test_structure_and_instructions(self):
        out = check_all()
        self.assertIn(out["os"], ("darwin", "linux", "windows"))
        names = {p["platform"] for p in out["platforms"]}
        self.assertTrue({"macos", "android", "ios", "windows", "appium"} <= names)
        for p in out["platforms"]:
            self.assertIn("checks", p)
            self.assertIsInstance(p["instructions"], list)
            self.assertIn("docs", p)
        android = next(p for p in out["platforms"] if p["platform"] == "android")
        if not any(c["name"] == "adb" and c["ok"] for c in android["checks"]):
            self.assertIn("adb", android["reason"])
            if out["os"] == "darwin":
                self.assertTrue(any("brew" in c for c in android["instructions"]))

    def test_api(self):
        client = Client()
        with self.settings(PLATFORM_AUTH_REQUIRED=False):
            r = client.get(f"/api/projects/{self.project.id}/environment-check")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertIn("platforms", data)
        self.assertIn("summary", data)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_driver_error_mentions_setup(self):
        from apps.testcases.models import TestCase as CaseModel, TestCaseVersion
        case = CaseModel.objects.create(project=self.project, code="TC-E", title="Android · 安装 · 成功",
                                        kind="app", current_version=1, tags=["platform:android"])
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[])
        r = Client().post(f"/api/testcases/{case.id}/run-platform",
                          data="{}", content_type="application/json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("环境准备", r.json()["error"])
