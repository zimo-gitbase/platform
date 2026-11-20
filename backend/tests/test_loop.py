"""阶段 5 闭环：评审、漂移、门禁、AI 质量。"""
from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.projects import loop
from apps.requirements_mgmt.models import Requirement, RequirementVersion
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion, CaseReview
from apps.traceability.models import RequirementCaseLink
from apps.codegen.models import TestCodeArtifact, CodeVersion


class LoopTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("loop", password="x")
        self.project = Project.objects.create(name="闭环项目", key="LOOP", owner=self.user)
        self.req = Requirement.objects.create(project=self.project, code="REQ-1", title="需求",
                                              current_version=1)
        RequirementVersion.objects.create(requirement=self.req, version_no=1, content="x")
        self.case = CaseModel.objects.create(project=self.project, code="TC-1", title="用例 · 正常 · 成功",
                                             kind="api", current_version=1, status="active", origin="llm")
        TestCaseVersion.objects.create(testcase=self.case, version_no=1, steps=[{"action": "x", "expected": "y"}])
        RequirementCaseLink.objects.create(requirement=self.req, requirement_version=1,
                                           testcase=self.case, testcase_version=1)

    def test_review_changes_status(self):
        loop.review_case(self.case, "reject", "步骤不可执行", self.user)
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, "disabled")
        self.assertTrue(CaseReview.objects.filter(case=self.case, action="reject").exists())

    def test_drift_detects_old_artifact_version(self):
        art = TestCodeArtifact.objects.create(testcase=self.case, kind="api", language="py",
                                              file_path="g.py", current_version=1)
        CodeVersion.objects.create(artifact=art, version_no=1, content="x",
                                   based_on_testcase_version=1, source="manual_edit")
        self.case.current_version = 2
        self.case.save(update_fields=["current_version"])
        out = loop.drift(self.project)
        self.assertEqual(out["stats"]["case_drift"], 1)

    def test_gate_blocks_low_coverage(self):
        out = loop.gate(self.project, min_coverage=1.0)
        self.assertTrue(out["passed"])
        req2 = Requirement.objects.create(project=self.project, code="REQ-2", title="未覆盖", current_version=1)
        out = loop.gate(self.project, min_coverage=1.0)
        self.assertFalse(out["passed"])
        self.assertTrue(out["blockers"])

    def test_gate_blocks_empty_project(self):
        empty = Project.objects.create(name="空项目", key="EMPTY", owner=self.user)
        out = loop.gate(empty, min_coverage=0.8)
        self.assertFalse(out["passed"])
        self.assertTrue(any("没有需求" in b for b in out["blockers"]))

    def test_ai_quality_counts(self):
        out = loop.ai_quality(self.project)
        row = next(r for r in out["by_origin"] if r["origin"] == "llm")
        self.assertEqual(row["total"], 1)
        self.assertEqual(row["approved"], 1)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_review_endpoint(self):
        client = Client()
        r = client.post(f"/api/testcases/{self.case.id}/review",
                        data='{"action":"needs_review","note":"补数据"}', content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, "needs_review")
