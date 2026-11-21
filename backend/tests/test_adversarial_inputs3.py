"""对抗性输入（第三批）：计划/并发/Appium 配置类型错误。"""
import json
from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model
from apps.projects.models import Project
from apps.testcases.models import TestCase, TestCaseVersion
from apps.executions.appium import AppiumDriver


class BadInput3Test(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("adv3", password="x")
        self.project = Project.objects.create(name="对抗3", key="ADV3", owner=self.user)
        self.case = TestCase.objects.create(project=self.project, code="C-1", title="c",
                                            kind="api", current_version=1)
        TestCaseVersion.objects.create(testcase=self.case, version_no=1, steps=[], test_data={})

    def post(self, url, body):
        return Client().post(url, data=json.dumps(body), content_type="application/json")

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_concurrent_bad_n(self):
        r = self.post(f"/api/testcases/{self.case.id}/run-concurrent",
                      {"base_url": "http://127.0.0.1:1", "n": "abc"})
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_plan_bad_ids(self):
        r = self.post(f"/api/projects/{self.project.id}/plans/",
                      {"name": "p", "testcase_ids": ["abc"]})
        self.assertEqual(r.status_code, 400, r.content)
        r = self.post(f"/api/projects/{self.project.id}/plans/",
                      {"name": "p", "testcase_ids": "abc"})
        self.assertEqual(r.status_code, 400, r.content)

    def test_appium_bad_caps_and_steps(self):
        d = AppiumDriver()
        out = d.run(None, {"platform": "android", "capabilities": "x", "steps": []}, 1)
        self.assertFalse(out["passed"])
        self.assertIn("capabilities", out["output"])
        out = d.run(None, {"platform": "android", "capabilities": {}, "steps": "x"}, 1)
        self.assertFalse(out["passed"])
        self.assertIn("steps", out["output"])
