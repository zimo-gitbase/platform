from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.projects.models import Project
from apps.projects import trend
from apps.requirements_mgmt.models import Requirement
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion
from apps.traceability.models import RequirementCaseLink
from apps.executions.models import TestPlan, ExecutionRun, ExecutionResult


class TrendTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("tr", password="x")
        self.project = Project.objects.create(name="趋势项目", key="TR", owner=self.user)

    def test_series_counts(self):
        req = Requirement.objects.create(project=self.project, code="REQ-1", title="需求", current_version=1)
        case = CaseModel.objects.create(project=self.project, code="TC-1", title="用例 · 正常 · 成功",
                                        kind="api", current_version=1, status="active")
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[])
        RequirementCaseLink.objects.create(requirement=req, requirement_version=1,
                                           testcase=case, testcase_version=1)
        plan, _ = TestPlan.objects.get_or_create(project=self.project, name="即时执行", defaults={"snapshot": {}})
        run = ExecutionRun.objects.create(plan=plan, status="finished")
        ExecutionResult.objects.create(run=run, testcase=case, testcase_version=1, status="failed")
        out = trend.build(self.project, 7)
        self.assertEqual(len(out["series"]), 7)
        self.assertEqual(sum(s["executions"] for s in out["series"]), 1)
        self.assertEqual(sum(s["failed"] for s in out["series"]), 1)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_endpoint(self):
        r = Client().get(f"/api/projects/{self.project.id}/trend?days=7")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["series"]), 7)

    def test_gate_command(self):
        from django.core.management import call_command
        from io import StringIO
        out = StringIO()
        call_command("gate_check", project="TR", min_coverage=0.0, stdout=out)
        self.assertIn("gate:", out.getvalue())
