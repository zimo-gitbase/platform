"""报告接口性能回归：查询条数上限、缓存可失效、N+1 守卫、请求级 SQL 计数。

优化前实测（项目 2，272 需求 / 331 用例 / 57 执行 / 112 缺陷）：build_report 43 条 SQL，
其中 10 条是「证据索引」里逐条 result.testcase.code 的 N+1。本测试构造
50 需求 / 100 用例 / 30 执行 / 20 缺陷的料，断言优化后冷启动 < 40 条、命中缓存 0 条。

不在这里断言绝对耗时（CI 机器抖动大），只断言「查询条数」这个稳定代理指标。
"""
from __future__ import annotations

import os
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from apps.core.querycount import audit_querysets
from apps.defects.models import Defect
from apps.executions.models import ExecutionResult, ExecutionRun, TestPlan
from apps.projects import standards
from apps.projects.models import Project
from apps.requirements_mgmt.models import Requirement
from apps.testcases.models import TestCase as CaseModel
from apps.traceability.models import RequirementCaseLink

REQUIREMENTS = 50
CASES = 100
EXECUTIONS = 30
DEFECTS = 20
QUERY_BUDGET = 40          # 优化前 43 条 → 优化后目标 < 40
MIDDLEWARE_PATH = "apps.core.querycount.QueryCountMiddleware"
BASE_MIDDLEWARE = list(settings.MIDDLEWARE)
WITH_QUERY_COUNT = BASE_MIDDLEWARE + [MIDDLEWARE_PATH]


class ReportPerfTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("perf-report", password="x")
        cls.project = Project.objects.create(name="报告性能", key="PERFREP", owner=cls.user)

        Requirement.objects.bulk_create([
            Requirement(project=cls.project, code=f"REQ-{i:03d}", title=f"需求 {i}")
            for i in range(1, REQUIREMENTS + 1)])
        tag_sets = [["类型:功能", "platform:web"],
                    ["类型:性能", "platform:api"],
                    ["platform:android", "平台未适配"],
                    []]
        CaseModel.objects.bulk_create([
            CaseModel(project=cls.project, code=f"TC-{i:03d}", title=f"用例 {i}", kind="api",
                      tags=tag_sets[i % len(tag_sets)])
            for i in range(CASES)])

        reqs = list(Requirement.objects.filter(project=cls.project).order_by("id"))
        cases = list(CaseModel.objects.filter(project=cls.project).order_by("id"))
        RequirementCaseLink.objects.bulk_create([
            RequirementCaseLink(requirement=reqs[i % len(reqs)], requirement_version=1,
                                testcase=cases[i], testcase_version=1)
            for i in range(len(cases))])

        plan = TestPlan.objects.create(project=cls.project, name="性能计划")
        run = ExecutionRun.objects.create(plan=plan)
        ExecutionResult.objects.bulk_create([
            ExecutionResult(run=run, testcase=cases[i % len(cases)], testcase_version=1,
                            status="failed",
                            evidence={"data_checks": [{"name": "row_count", "passed": i % 2 == 0}]})
            for i in range(EXECUTIONS)])
        Defect.objects.bulk_create([
            Defect(project=cls.project, code=f"BUG-{i:03d}", title=f"缺陷 {i}",
                   severity=["critical", "major", "minor"][i % 3],
                   status="closed" if i % 2 == 0 else "new")
            for i in range(DEFECTS)])

    def setUp(self):
        # bulk_create 不走 post_save，手动失效一次，保证每个用例都是冷启动
        standards.invalidate_report_cache()

    def _build(self, **kwargs):
        with CaptureQueriesContext(connection) as captured:
            report = standards.build_report(self.project, **kwargs)
        return report, len(captured.captured_queries)

    # ---- 数据正确性：优化不能改语义 -------------------------------------
    def test_numbers_unchanged(self):
        report, _ = self._build(use_cache=False)
        self.assertEqual(report["scope"]["requirements"], REQUIREMENTS)
        self.assertEqual(report["scope"]["cases"], CASES)
        self.assertEqual(report["scope"]["covered_requirements"], REQUIREMENTS)
        self.assertEqual(report["scope"]["coverage_rate"], 1.0)
        self.assertEqual(report["results"]["executions"], EXECUTIONS)
        self.assertEqual(report["results"]["failed"], EXECUTIONS)
        self.assertEqual(report["results"]["data_check_failures"], EXECUTIONS // 2)
        self.assertEqual(report["incidents"]["total"], DEFECTS)
        self.assertEqual(report["incidents"]["open"], DEFECTS // 2)
        self.assertEqual(sum(report["incidents"]["by_severity"].values()), DEFECTS // 2)
        self.assertEqual(len(report["scope"]["untested_platform_cases"]), CASES // 4)
        self.assertEqual(report["approach"]["untagged_cases"], CASES // 2)  # 4 组标签里 2 组没有「类型:」
        self.assertEqual(len(report["evidence"]["latest_defects"]), 10)
        self.assertEqual(len(report["evidence"]["latest_executions"]), 10)
        self.assertIn("## 7. 退出准则", report["markdown"])

    # ---- 核心指标：查询条数 ---------------------------------------------
    def test_query_count_under_budget(self):
        _, count = self._build(use_cache=False)
        message = f"报告构建动用 {count} 条 SQL，超出预算 {QUERY_BUDGET}（优化前 43）"
        self.assertLess(count, QUERY_BUDGET, message)

    def test_query_count_flat_when_executions_grow(self):
        """N+1 守卫：再加 20 条执行结果，查询条数不能涨。"""
        _, before = self._build(use_cache=False)
        plan = TestPlan.objects.create(project=self.project, name="追加计划")
        run = ExecutionRun.objects.create(plan=plan)
        cases = list(CaseModel.objects.filter(project=self.project).order_by("id"))
        ExecutionResult.objects.bulk_create([
            ExecutionResult(run=run, testcase=cases[i % len(cases)], testcase_version=1,
                            status="failed", evidence={"data_checks": []})
            for i in range(20)])
        _, after = self._build(use_cache=False)
        message = (f"执行条目从 {EXECUTIONS} 增到 {EXECUTIONS + 20} 后 SQL 由 {before} 变 {after}，"
                   "说明证据索引存在 N+1")
        self.assertEqual(after, before, message)

    # ---- 缓存：能命中、能失效、能绕过 ------------------------------------
    def test_cache_second_call_costs_nothing(self):
        _, first = self._build()
        second_report, second = self._build()
        self.assertGreater(first, 0)
        self.assertEqual(second, 0, f"缓存命中仍打了 {second} 条 SQL")
        self.assertEqual(second_report["incidents"]["total"], DEFECTS)

    def test_cache_invalidated_by_new_data(self):
        first, _ = self._build()
        Defect.objects.create(project=self.project, code="BUG-NEW", title="新缺陷",
                              severity="critical", status="new")
        second, count = self._build()
        self.assertGreater(count, 0, "写库后缓存必须失效，不能继续返回旧报告")
        self.assertEqual(second["incidents"]["total"], first["incidents"]["total"] + 1)
        self.assertEqual(second["incidents"]["by_severity"]["critical"],
                         first["incidents"]["by_severity"]["critical"] + 1)

    def test_invalidate_report_cache_forces_rebuild(self):
        self._build()
        standards.invalidate_report_cache()
        _, count = self._build()
        self.assertGreater(count, 0)

    def test_use_cache_false_bypasses_cache(self):
        self._build()
        _, count = self._build(use_cache=False)
        self.assertGreater(count, 0, "use_cache=False 必须穿透缓存重新统计")

    # ---- 审计工具 -------------------------------------------------------
    def test_audit_querysets_reports_tables_and_patterns(self):
        result = audit_querysets(
            self.project, limit=5,
            builders=[("standards.build_report",
                       lambda p: standards.build_report(p, use_cache=False))])
        audit = result["audits"][0]
        self.assertEqual(result["project"]["id"], self.project.id)
        self.assertGreater(audit["total"], 0)
        self.assertIn("testcases_testcase", audit["by_table"])
        self.assertTrue(audit["repeated"], "重复 SQL 模板（N+1 特征）应被识别出来")
        self.assertLessEqual(len(audit["slowest"]), 5)

    # ---- 请求级 SQL 计数中间件 ------------------------------------------
    @override_settings(DEBUG=True, PLATFORM_AUTH_REQUIRED=False, MIDDLEWARE=WITH_QUERY_COUNT)
    @mock.patch.dict(os.environ, {"PLATFORM_QUERY_COUNT_THRESHOLD": "1"})
    def test_middleware_sets_header_and_warns(self):
        with self.assertLogs("platform.querycount", level="WARNING") as logs:
            resp = Client().get(f"/api/projects/{self.project.id}/standard-report")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("X-Query-Count", resp)
        self.assertGreater(int(resp["X-Query-Count"]), 1)
        self.assertTrue(any("SQL 查询" in line for line in logs.output), logs.output)

    @override_settings(DEBUG=True, PLATFORM_AUTH_REQUIRED=False, MIDDLEWARE=WITH_QUERY_COUNT)
    @mock.patch.dict(os.environ, {"PLATFORM_QUERY_COUNT_THRESHOLD": "100000"})
    def test_middleware_quiet_below_threshold(self):
        resp = Client().get("/api/health/")
        self.assertIn("X-Query-Count", resp)
        self.assertGreaterEqual(int(resp["X-Query-Count"]), 0)

    @override_settings(DEBUG=False, PLATFORM_AUTH_REQUIRED=False, MIDDLEWARE=WITH_QUERY_COUNT)
    @mock.patch.dict(os.environ, {"PLATFORM_LOG_QUERY_COUNT": ""})
    def test_middleware_disabled_without_debug_or_env(self):
        resp = Client().get("/api/health/")
        self.assertNotIn("X-Query-Count", resp.headers)

    @override_settings(DEBUG=False, PLATFORM_AUTH_REQUIRED=False, MIDDLEWARE=WITH_QUERY_COUNT)
    @mock.patch.dict(os.environ, {"PLATFORM_LOG_QUERY_COUNT": "1"})
    def test_middleware_enabled_by_env(self):
        resp = Client().get("/api/health/")
        self.assertIn("X-Query-Count", resp)
