"""需求变更 → 用例自动再生。"""
import json
from unittest.mock import patch

from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.requirements_mgmt.models import Requirement, RequirementVersion
from apps.testcases.models import TestCase, TestCaseVersion
from apps.traceability.models import RequirementCaseLink


class RegenTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("rg", password="x")
        self.project = Project.objects.create(name="再生项目", key="RGN", owner=self.user)
        self.req = Requirement.objects.create(project=self.project, code="REQ-901",
                                              title="登录", current_version=1, status="active")
        RequirementVersion.objects.create(requirement=self.req, version_no=1,
                                          content="# 登录\n支持账密登录。")
        self.case = TestCase.objects.create(project=self.project, code="TC-901", title="登录成功",
                                            kind="api", current_version=1, status="active")
        TestCaseVersion.objects.create(testcase=self.case, version_no=1,
                                       steps=[{"action": "输入账号密码", "expected": "登录成功"}],
                                       test_data={"request": {"method": "POST", "path": "/login"}})
        RequirementCaseLink.objects.create(requirement=self.req, requirement_version=1,
                                           testcase=self.case, testcase_version=1)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_upgrade_triggers_regeneration(self):
        r = Client().post(f"/api/requirements/{self.req.id}/upgrade",
                          data=json.dumps({"content": "# 登录\n支持账密登录与扫码登录。",
                                           "change_note": "新增扫码"}),
                          content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        regen = r.json()["regen"]
        self.assertEqual(len(regen["regenerated"]), 1)
        self.case.refresh_from_db()
        self.assertEqual(self.case.current_version, 2)
        self.assertEqual(self.case.status, "needs_review")
        v2 = self.case.versions.get(version_no=2)
        self.assertTrue(any("扫码" in (s.get("action") or "") for s in v2.steps), v2.steps)
        self.assertEqual(v2.test_data["regen"]["requirement"], "REQ-901")
        self.assertTrue(RequirementCaseLink.objects.filter(
            requirement=self.req, requirement_version=2, testcase=self.case,
            testcase_version=2).exists())

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_identical_content_not_regenerated(self):
        r = Client().post(f"/api/requirements/{self.req.id}/upgrade",
                          data=json.dumps({"content": "# 登录\n支持账密登录。"}),
                          content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["regen"]["regenerated"], [])
        self.case.refresh_from_db()
        self.assertEqual(self.case.current_version, 1)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_manual_regen_with_llm(self):
        Client().post(f"/api/requirements/{self.req.id}/upgrade",
                      data=json.dumps({"content": "# 登录\n支持账密登录与扫码登录。"}),
                      content_type="application/json")
        fake = {"steps": [{"action": "扫码登录", "expected": "进入首页"}], "preconditions": "有扫码权限",
                "change_summary": "新增扫码"}
        with patch("apps.core.llm.configured", return_value=True), \
                patch("apps.core.llm.chat_json", return_value=fake):
            r = Client().post(f"/api/requirements/{self.req.id}/regenerate",
                              data=json.dumps({"use_llm": True}),
                              content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["regenerated"])
        self.case.refresh_from_db()
        v = self.case.versions.get(version_no=self.case.current_version)
        self.assertEqual(v.source, "ai_generated")
        self.assertEqual(v.steps[0]["action"], "扫码登录")

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_regen_updates_request_data_checks_and_triggers_regression(self):
        from apps.executions.models import ExecutionRun
        r = Client().post(
            f"/api/requirements/{self.req.id}/upgrade",
            data=json.dumps({
                "content": "# 登录\n支持账密登录。\nPOST /api/v2/qrcode-login 扫码登录且 token 非空",
                "change_note": "升级扫码接口",
            }),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        regen = r.json()["regen"]
        self.assertTrue(regen["regression"]["triggered"])
        self.assertIn("TC-901", regen["regression"]["selected_cases"])
        run_id = regen["regression"]["run_id"]
        self.assertTrue(ExecutionRun.objects.filter(id=run_id, status="scheduled").exists())

        self.case.refresh_from_db()
        v2 = self.case.versions.get(version_no=2)
        self.assertEqual(v2.test_data["request"]["path"], "/api/v2/qrcode-login")
        self.assertEqual(v2.test_data["request"]["regen_version"], 2)
        self.assertGreaterEqual(len(v2.test_data["data_checks"]), 1)

    def test_calculate_recall_rate_and_derive_http_patterns(self):
        from apps.defects.models import Defect, DefectVersion
        from apps.projects.models import DiscoveredApi
        from apps.projects.benchmarks import calculate_recall_rate, seed_reproduction_cases

        DiscoveredApi.objects.create(project=self.project, method="POST", path="/api/v2/pay")
        d1 = Defect.objects.create(project=self.project, code="BUG-901", title="支付接口 500", severity="high")
        DefectVersion.objects.create(
            defect=d1,
            version_no=1,
            description="请求 POST /api/v2/pay 时报错，期望状态码: 200",
        )
        d2 = Defect.objects.create(project=self.project, code="BUG-902", title="样式错位", severity="low")
        DefectVersion.objects.create(defect=d2, version_no=1, description="按钮偏移 2px")

        seeded = seed_reproduction_cases(self.project)
        self.assertEqual(len(seeded), 1)
        self.assertEqual(seeded[0].steps[0]["path"], "/api/v2/pay")
        seeded[0].status = "passed"
        seeded[0].save(update_fields=["status"])

        recall = calculate_recall_rate(self.project)
        self.assertEqual(recall["total_defects"], 2)
        self.assertEqual(recall["covered_defects"], 1)
        self.assertEqual(recall["reproduced_defects"], 1)
        self.assertEqual(recall["recall_rate"], 50.0)
        self.assertEqual(len(recall["missing_cases"]), 1)
        self.assertEqual(recall["missing_cases"][0]["code"], "BUG-902")
