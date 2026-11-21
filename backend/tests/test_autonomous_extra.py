from django.test import TestCase
from django.contrib.auth import get_user_model
from apps.projects.models import Project, BenchmarkRun
from apps.testcases.models import TestCase as TestCaseModel
from apps.testcases.services import create_testcase
from apps.executions.models import ExecutionRun, ExecutionResult, TestPlan
from apps.defects.models import Defect, DefectVersion
from apps.projects.defect_feedback import analyze_defect_patterns, synthesize_defensive_testcases
from apps.projects.autonomous import run_autonomous_cycle
from django.core.management import call_command
import io

User = get_user_model()


class AutonomousTestingTestSuite(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="auto_tester", password="pwd")
        self.project = Project.objects.create(name="AutoTestProject", key="ATP", owner=self.user)

    def test_defect_feedback_analysis_and_synthesis(self):
        # 1. 创建历史缺陷
        d1 = Defect.objects.create(
            project=self.project, code="BUG-001", title="POST /api/v1/orders 500 Internal Server Error",
            severity="critical", source="execution"
        )
        DefectVersion.objects.create(
            defect=d1, version_no=1, description="向 /api/v1/orders 发送空 body 导致未捕获异常崩溃",
            status_snapshot="new"
        )

        analysis = analyze_defect_patterns(self.project)
        self.assertEqual(analysis["total_defects"], 1)
        self.assertTrue(any(p["type"] == "server_error_5xx" for p in analysis["patterns"]))
        self.assertTrue(any("/api/v1/orders" in ep["path"] for ep in analysis["high_risk_endpoints"]))

        # 2. 缺陷反哺用例合成
        res = synthesize_defensive_testcases(self.project, user=self.user, max_cases=5)
        self.assertEqual(res["defects_analyzed"], 1)
        self.assertGreaterEqual(len(res["cases_created"]), 1)
        self.assertTrue(TestCaseModel.objects.filter(project=self.project, title__icontains="缺陷反哺").exists())

    def test_backfill_and_evaluate_attribution_command(self):
        # 创建用例与带证据的失败执行结果
        case = create_testcase(self.project, "测试接口", kind="api", user=self.user)
        plan = TestPlan.objects.create(project=self.project, name="计划")
        run = ExecutionRun.objects.create(plan=plan, status="failed")

        r1 = ExecutionResult.objects.create(
            run=run, testcase=case, testcase_version=1, status="failed",
            evidence={"output": "ConnectionRefusedError: Connection refused on port 8000"}
        )
        r2 = ExecutionResult.objects.create(
            run=run, testcase=case, testcase_version=1, status="failed",
            evidence={"output": "HTTP 404 Not Found"}
        )
        r3 = ExecutionResult.objects.create(
            run=run, testcase=case, testcase_version=1, status="failed",
            evidence={"output": "AssertionError: Expected 200 but got 500"}
        )

        # 运行回填命令
        out = io.StringIO()
        call_command("backfill_attribution", project_id=self.project.id, stdout=out)
        r1.refresh_from_db()
        r2.refresh_from_db()
        r3.refresh_from_db()

        self.assertEqual(r1.attribution.get("category"), "environment")
        self.assertEqual(r2.attribution.get("category"), "contract")
        self.assertEqual(r3.attribution.get("category"), "product")

    def test_autonomous_cycle_execution(self):
        # 创建一个简单需求与用例
        create_testcase(self.project, "登录接口 P0", kind="api", user=self.user)

        res = run_autonomous_cycle(
            self.project,
            code_dir="",
            base_url="",
            auto_code=False,
            user=self.user
        )

        self.assertEqual(res["status"], "success")
        self.assertIn(res["verdict"], ["pass", "conditional", "fail"])
        self.assertIn("summary", res)
        self.assertTrue(len(res["stages"]) >= 6)
        self.assertIn("AI 测试主管自主巡检简报", res["brief"])
