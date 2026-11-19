"""验收修复 A 组（R44/R57/R61）：
- 追溯矩阵导出 CSV 含需求编号与孤儿缺陷段；
- 缺陷详情在 LLM 被打桩成 sleep 5 秒时仍 <2 秒返回且含规则版建议；
- 刷新接口调 LLM 一次后写入缓存，第二次详情不再调 LLM；
- assign/status 变更后 AuditLog 各 +1 条；
- 审计列表按 project_id 过滤正确。
注：traceability_export / refresh_fix_suggestion_view / list_audit_logs 三个
新路由由主代理统一接线，本测试直接调视图函数（RequestFactory）验证，
已接线的 defect_detail / assign / status 走测试客户端。
"""
import json
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase as DjangoTestCase, Client, RequestFactory

from apps.core.models import AuditLog
from apps.defects.models import Defect
from apps.defects.views import refresh_fix_suggestion_view
from apps.core.audit_views import list_audit_logs
from apps.projects.models import Project
from apps.requirements_mgmt.models import Requirement
from apps.testcases.models import TestCase
from apps.traceability.models import CaseDefectLink, RequirementCaseLink
from apps.traceability.views import traceability_export


class AcceptanceFixesATest(DjangoTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="a-owner")
        self.other_owner = get_user_model().objects.create_user(username="a-other")
        self.project = Project.objects.create(name="验收项目", key="ACCA", owner=self.owner)
        self.other_project = Project.objects.create(name="别的项目", key="ACCB", owner=self.other_owner)
        self.req = Requirement.objects.create(project=self.project, code="REQ-001",
                                              title="登录，含逗号\n换行标题")
        self.case = TestCase.objects.create(project=self.project, code="TC-001",
                                            title="登录正向", kind="api")
        RequirementCaseLink.objects.create(requirement=self.req, testcase=self.case,
                                           requirement_version=1, testcase_version=1)
        self.defect = Defect.objects.create(project=self.project, code="BUG-001",
                                            title="登录 500", reporter=self.owner)
        CaseDefectLink.objects.create(testcase=self.case, defect=self.defect,
                                      testcase_version=1)
        # 孤儿缺陷：无需求关联
        self.orphan = Defect.objects.create(project=self.project, code="BUG-002",
                                            title="孤儿缺陷", reporter=self.owner)
        self.client = Client()
        self.factory = RequestFactory()

    def test_export_csv_has_requirement_and_orphan_section(self):
        req = self.factory.get(f"/api/projects/{self.project.id}/traceability/export")
        resp = traceability_export(req, self.project.id)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp["Content-Type"])
        self.assertIn(f"traceability-{self.project.id}.csv", resp["Content-Disposition"])
        text = resp.content.decode("utf-8")
        self.assertIn("REQ-001", text)
        self.assertIn("需求编号", text)
        self.assertIn("是否覆盖", text)
        self.assertIn("孤儿缺陷", text)
        self.assertIn("BUG-002", text)
        self.assertIn("孤儿缺陷", text)
        # 含逗号/换行的标题被 csv 模块正确转义：解析后仍是一行一需求
        import csv, io
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[1][0], "REQ-001")
        self.assertIn("登录，含逗号", rows[1][1])

    def test_defect_detail_fast_without_llm(self):
        def _slow(*args, **kwargs):
            time.sleep(5)
            raise AssertionError("详情不应调用大模型路径")

        with mock.patch("apps.defects.suggestions.build_fix_suggestion", side_effect=_slow):
            start = time.monotonic()
            resp = self.client.get(f"/api/defects/{self.defect.id}/")
            elapsed = time.monotonic() - start
        self.assertEqual(resp.status_code, 200)
        self.assertLess(elapsed, 2, f"详情耗时 {elapsed:.2f}s，超过 2 秒")
        data = json.loads(resp.content)
        self.assertIn("规则分析", data["fix_suggestion"]["summary"])
        self.assertEqual(data["fix_suggestion_source"], "rule")
        self.assertTrue(data["fix_suggestion_pending"])

    def test_refresh_writes_cache_and_detail_skips_llm(self):
        llm_result = {"possible_causes": ["LLM 根因：空指针"], "steps": ["LLM 步骤：修空指针"]}
        with mock.patch("apps.core.llm.configured", return_value=True), \
                mock.patch("apps.defects.suggestions._llm_suggestion", return_value=llm_result):
            req = self.factory.post(f"/api/defects/{self.defect.id}/fix-suggestion")
            resp = refresh_fix_suggestion_view(req, self.defect.id)
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["fix_suggestion_source"], "llm")
        self.assertTrue(data["llm_available"])
        self.assertIn("LLM 根因", data["fix_suggestion"]["possible_causes"][0])
        self.defect.refresh_from_db()
        self.assertEqual(self.defect.fix_suggestion["source"], "llm")
        self.assertIsNotNone(self.defect.fix_suggestion_at)
        # 第二次详情：缓存 24h 内有效，不再调 LLM（调了就抛错）
        with mock.patch("apps.defects.suggestions.build_fix_suggestion",
                        side_effect=AssertionError("不应再调大模型路径")), \
                mock.patch("apps.defects.suggestions._llm_suggestion",
                           side_effect=AssertionError("不应再调 LLM")):
            resp = self.client.get(f"/api/defects/{self.defect.id}/")
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["fix_suggestion_source"], "cache")
        self.assertFalse(data["fix_suggestion_pending"])
        self.assertIn("LLM 根因", data["fix_suggestion"]["possible_causes"][0])

    def test_refresh_llm_unavailable_returns_rule(self):
        with mock.patch("apps.core.llm.configured", return_value=False):
            req = self.factory.post(f"/api/defects/{self.defect.id}/fix-suggestion")
            resp = refresh_fix_suggestion_view(req, self.defect.id)
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["fix_suggestion_source"], "rule")
        self.assertFalse(data["llm_available"])

    def test_assign_and_status_write_audit_logs(self):
        before = AuditLog.objects.count()
        resp = self.client.post(f"/api/defects/{self.defect.id}/assign",
                                data=json.dumps({"assignee": "handler1"}),
                                content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(AuditLog.objects.count(), before + 1)
        log = AuditLog.objects.latest("id")
        self.assertEqual(log.action, "defect.assign")
        self.assertEqual(log.detail.get("project_id"), self.project.id)
        resp = self.client.post(f"/api/defects/{self.defect.id}/status",
                                data=json.dumps({"status": "fixing"}),
                                content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(AuditLog.objects.count(), before + 2)
        log = AuditLog.objects.latest("id")
        self.assertEqual(log.action, "defect.status_change")
        self.assertEqual(log.detail.get("project_id"), self.project.id)

    def test_audit_list_filters_by_project(self):
        from apps.core.audit import log_audit
        log_audit(self.owner, "defect.assign", "defect", self.defect.id,
                  {"project_id": self.project.id})
        log_audit(self.other_owner, "defect.assign", "defect", 999,
                  {"project_id": self.other_project.id})
        req = self.factory.get(f"/api/audit-logs?project_id={self.project.id}")
        resp = list_audit_logs(req)
        self.assertEqual(resp.status_code, 200)
        logs = json.loads(resp.content)["logs"]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["detail"]["project_id"], self.project.id)
        self.assertEqual(logs[0]["actor"], "a-owner")
        # 不带 project_id 时两条都在；按 action 过滤
        req = self.factory.get("/api/audit-logs?action=defect.assign")
        logs = json.loads(list_audit_logs(req).content)["logs"]
        self.assertEqual(len(logs), 2)
