"""阶段 4 判断器：发布结论规则、证据、AI 摘要。"""
from unittest.mock import patch
from django.test import TestCase, Client
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.projects import release
from apps.defects.models import Defect
from apps.requirements_mgmt.models import Requirement, RequirementVersion
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion
from apps.traceability.models import RequirementCaseLink
from apps.executions.models import ExecutionRun, ExecutionResult
from apps.core import llm


class ReleaseDecisionTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("rel", password="x")
        self.project = Project.objects.create(name="发布项目", key="REL", owner=self.user)

    def _case(self, code="TC-001"):
        case = CaseModel.objects.create(project=self.project, code=code, title="用例 · 正常 · 成功",
                                        kind="api", current_version=1, status="active")
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[{"action": "x", "expected": "y"}])
        return case

    def test_block_on_critical(self):
        Defect.objects.create(project=self.project, code="BUG-1", title="崩", severity="critical",
                              status="new", current_version=1)
        out = release.decide(self.project)
        self.assertEqual(out["verdict"], "block")
        self.assertTrue(any("critical" in r for r in out["reasons"]))
        self.assertTrue(out["evidence"])

    def test_review_on_failures(self):
        case = self._case()
        run = ExecutionRun.objects.create(plan=None, status="finished") if False else None
        from apps.executions.models import TestPlan
        plan, _ = TestPlan.objects.get_or_create(project=self.project, name="即时执行", defaults={"snapshot": {}})
        run = ExecutionRun.objects.create(plan=plan, status="finished")
        ExecutionResult.objects.create(run=run, testcase=case, testcase_version=1, status="failed",
                                       evidence={"data_checks": [{"table": "t", "passed": False}]})
        out = release.decide(self.project)
        self.assertEqual(out["verdict"], "review")
        self.assertTrue(any("数据库断言" in r for r in out["reasons"]))

    def test_platform_gap_forces_review(self):
        CaseModel.objects.create(project=self.project, code="TC-9", title="Android · 安装 · 成功",
                                 kind="app", current_version=1, tags=["platform:android", "平台未适配"])
        out = release.decide(self.project)
        self.assertEqual(out["verdict"], "review")
        self.assertTrue(any("未适配平台" in r for r in out["reasons"]))
        self.assertTrue(any(e["type"] == "platform_gaps" for e in out["evidence"]))

    def test_go_when_clean(self):
        req = Requirement.objects.create(project=self.project, code="REQ-1", title="需求", current_version=1)
        RequirementVersion.objects.create(requirement=req, version_no=1, content="x")
        case = self._case()
        RequirementCaseLink.objects.create(requirement=req, requirement_version=1, testcase=case, testcase_version=1)
        out = release.decide(self.project)
        self.assertEqual(out["verdict"], "go")

    def test_llm_summary_used(self):
        original = llm.chat_json
        llm.chat_json = lambda *a, **k: {"summary": "仅依据证据：无 critical，建议发布", "risks": []}
        self.addCleanup(setattr, llm, "chat_json", original)
        with patch.object(llm, "configured", return_value=False):
            self.assertEqual(release.decide(self.project, use_llm=True)["source"], "rule")
        with patch.object(llm, "configured", return_value=True):
            out = release.decide(self.project, use_llm=True)
        self.assertEqual(out["source"], "llm")
        self.assertIn("建议发布", out["summary"])

    def test_endpoint(self):
        client = Client()
        with self.settings(PLATFORM_AUTH_REQUIRED=False):
            r = client.post(f"/api/projects/{self.project.id}/release-decision",
                            data="{}", content_type="application/json")
        self.assertEqual(r.status_code, 201)
        self.assertIn(r.json()["verdict"], ("go", "review", "block"))
