"""一键全流程 + AI 测试主管验收：
- 只启用环境自检 + 用例准备时，全流程能跑完、数字正确、裁决与简报生成；
- 执行阶段打桩返回失败时裁决为 fail，缺陷编号被收集；
- 大模型未配置时主管简报走规则版并落库；
- 报告（md/html）含项目名与结论；
- API 冒烟：创建/详情/报告/简报接口。
重型域服务（run_plan 等）在需要时用 mock 打桩，run_pipeline 同步直调不等待线程。
"""
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase as DjangoTestCase, Client

from apps.projects.models import Project
from apps.requirements_mgmt.models import Requirement
from apps.testcases.models import TestCase
from apps.executions.plans import create_plan
from apps.pipeline import services
from apps.pipeline import report as report_mod
from apps.pipeline.models import PipelineRun, SupervisorBrief


class PipelineTest(DjangoTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="pipeline-owner")
        self.project = Project.objects.create(name="全流程项目", key="PIPE", owner=self.owner)
        self.req = Requirement.objects.create(project=self.project, code="REQ-001", title="用户登录")
        self.case = TestCase.objects.create(project=self.project, code="TC-001",
                                            title="登录正向用例", kind="api")

    def _stages(self, run):
        return {s["key"]: s for s in run.stages}

    def test_env_and_prepare_only(self):
        run = PipelineRun.objects.create(project=self.project, name="轮次一", config={
            "env_check": True, "auto_cases": True, "auto_code": False,
            "execute_plan": False, "fuzz": False, "security_engines": []})
        services.run_pipeline(run.id)
        run.refresh_from_db()
        self.assertEqual(run.status, "done")
        stages = self._stages(run)
        self.assertEqual(stages["env_check"]["status"], "done")
        self.assertEqual(stages["prepare_cases"]["status"], "done")
        self.assertEqual(stages["generate_code"]["status"], "skipped")
        self.assertEqual(stages["execute_plan"]["status"], "skipped")
        self.assertEqual(stages["security"]["status"], "skipped")
        prep = run.summary["prepare_cases"]
        self.assertEqual(prep["requirements"], 1)
        self.assertGreaterEqual(prep["generated"], 1)
        self.assertEqual(prep["uncovered_requirements"], 0)
        self.assertIn(run.verdict, ("pass", "conditional"))
        # 收尾自动生成主管简报并回写
        self.assertTrue(run.ai_brief)
        self.assertTrue(SupervisorBrief.objects.filter(
            project=self.project, pipeline_run=run, source="pipeline").exists())

    @mock.patch("apps.pipeline.services.run_plan")
    def test_execute_failure_verdict_fail(self, mock_run_plan):
        plan = create_plan(self.project, "回归计划", [self.case.id])
        mock_run_plan.return_value = {
            "run_id": 99, "total": 1, "passed": 0, "failed": 1, "skipped": 0,
            "details": [{"code": "TC-001", "status": "failed",
                         "defect": {"id": 1, "code": "BUG-001", "created": True}}]}
        run = PipelineRun.objects.create(project=self.project, name="轮次二", config={
            "env_check": False, "prepare_cases": False, "auto_code": False,
            "execute_plan": True, "plan_id": plan.id, "security_engines": []})
        services.run_pipeline(run.id)
        run.refresh_from_db()
        self.assertEqual(run.status, "done")
        self.assertEqual(run.verdict, "fail")
        ex = run.summary["execute_plan"]
        self.assertEqual(ex["failed"], 1)
        self.assertEqual(ex["defect_codes"], ["BUG-001"])
        self.assertEqual(self._stages(run)["execute_plan"]["status"], "done")
        self.assertTrue(run.summary["verdict_reasons"])

    def test_brief_rule_based_when_llm_unconfigured(self):
        with mock.patch("apps.pipeline.services.llm.configured", return_value=False):
            brief = services.generate_brief(self.project)
        self.assertIn("【结论】", brief.content)
        self.assertIn("规则版", brief.content)
        self.assertEqual(brief.source, "manual")
        self.assertEqual(SupervisorBrief.objects.filter(project=self.project).count(), 1)

    def test_report_md_and_html(self):
        run = PipelineRun.objects.create(project=self.project, name="轮次四", config={
            "env_check": False, "prepare_cases": False, "execute_plan": False,
            "security_engines": []})
        services.run_pipeline(run.id)
        run.refresh_from_db()
        md = report_mod.build_report_md(run)
        self.assertIn(self.project.name, md)
        self.assertIn("结论", md)
        page = report_mod.build_report_html(run)
        self.assertIn("<html", page)
        self.assertIn(self.project.name, page)

    def test_api_smoke(self):
        client = Client()
        resp = client.post(f"/api/projects/{self.project.id}/pipeline-runs",
                           data=json.dumps({"name": "接口轮次", "config": {
                               "env_check": False, "prepare_cases": False,
                               "execute_plan": False}}),
                           content_type="application/json")
        self.assertEqual(resp.status_code, 201)
        run_id = resp.json()["id"]
        detail = client.get(f"/api/pipeline-runs/{run_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["name"], "接口轮次")
        listing = client.get(f"/api/projects/{self.project.id}/pipeline-runs")
        self.assertEqual(listing.status_code, 200)
        self.assertGreaterEqual(len(listing.json()["runs"]), 1)
        rep = client.get(f"/api/pipeline-runs/{run_id}/report?format=md")
        self.assertEqual(rep.status_code, 200)
        self.assertIn("结论", rep.content.decode("utf-8"))
        brief_resp = client.post(f"/api/projects/{self.project.id}/supervisor/brief",
                                 data=json.dumps({}), content_type="application/json")
        self.assertEqual(brief_resp.status_code, 201)
        self.assertIn("【结论】", brief_resp.json()["content"])
        briefs = client.get(f"/api/projects/{self.project.id}/supervisor/briefs")
        self.assertEqual(briefs.status_code, 200)
        self.assertGreaterEqual(len(briefs.json()["briefs"]), 1)
