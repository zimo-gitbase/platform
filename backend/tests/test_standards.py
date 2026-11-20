"""阶段 8：ISO/IEC 29119 对齐报告。"""
import json
from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.projects.standards import build_report
from apps.requirements_mgmt.models import Requirement, RequirementVersion
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion
from apps.traceability.models import RequirementCaseLink
from apps.defects.models import Defect


class StandardReportTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("std8", password="x")
        self.project = Project.objects.create(name="标准项目", key="STD8", owner=self.user)
        self.req = Requirement.objects.create(project=self.project, code="REQ-1", title="登录",
                                              current_version=1)
        RequirementVersion.objects.create(requirement=self.req, version_no=1, content="x")
        self.case = CaseModel.objects.create(project=self.project, code="TC-1", title="登录 · 正常 · 成功",
                                             kind="api", current_version=1, tags=["类型:功能", "platform:web"])
        TestCaseVersion.objects.create(testcase=self.case, version_no=1, steps=[])
        RequirementCaseLink.objects.create(requirement=self.req, requirement_version=1,
                                           testcase=self.case, testcase_version=1)

    def test_report_numbers_and_sections(self):
        Defect.objects.create(project=self.project, code="BUG-1", title="崩", severity="major",
                              status="new", current_version=1)
        r = build_report(self.project)
        self.assertEqual(r["scope"]["requirements"], 1)
        self.assertEqual(r["scope"]["cases"], 1)
        self.assertEqual(r["incidents"]["open"], 1)
        self.assertEqual(r["scope"]["coverage_rate"], 1.0)
        self.assertIn("## 7. 退出准则", r["markdown"])
        self.assertIn("缺陷总数 1", r["markdown"])
        self.assertTrue(r["exit_passed"])  # major 1 个 ≤2，其余准则满足

    def test_untested_platform_listed(self):
        CaseModel.objects.create(project=self.project, code="TC-2", title="Android · 安装 · 成功",
                                 kind="app", current_version=1,
                                 tags=["类型:安装升级", "platform:android", "平台未适配"])
        r = build_report(self.project)
        self.assertIn("TC-2", r["scope"]["untested_platform_cases"])
        self.assertIn("未适配平台用例", r["markdown"])
        self.assertFalse(r["exit_passed"])  # 未适配平台用例 → 退出准则未通过

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_endpoint_markdown(self):
        r = Client().get(f"/api/projects/{self.project.id}/standard-report?format=markdown")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/markdown", r["Content-Type"])
        self.assertIn("软件测试报告", r.content.decode())
