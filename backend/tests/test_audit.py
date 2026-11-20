"""能力自评：事实来源、缺口与下一步。"""
from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project, ProjectKnowledge
from apps.projects.audit import audit


class AuditTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("au", password="x")
        self.project = Project.objects.create(name="自评项目", key="AUD", owner=self.user)
        self.sections = {
            "requirements": [{"code": "REQ-1"}],
            "apis": [{"method": "GET", "path": "/x"}],
            "data_model": [{"name": "t", "columns": [{"name": "id", "type": "int"}]}],
            "code_map": {"files": 12},
            "elements": {"element_count": 0, "page_count": 0},
            "history": {"testcases": 1, "executions": 1},
            "stack_profile": {"capabilities": {"database": [{"tech": "sqlite"}]}, "platforms": ["api"]},
            "capability_matrix": {"supported": [
                {"capability": "database", "capability_label": "数据库", "tech": "sqlite",
                 "adapter": "dbcheck.sqlite"}],
                "gaps": [{"capability": "queue", "capability_label": "消息队列", "tech": "kafka",
                          "adapter": ""}]},
        }
        ProjectKnowledge.objects.create(project=self.project, sections=self.sections, status="ready")

    def test_audit_rows_and_gaps(self):
        out = audit(self.project, include_env=False)
        self.assertTrue(out["has_knowledge"])
        by_name = {r["name"]: r for r in out["rows"]}
        self.assertEqual(by_name["数据模型"]["status"], "supported")
        self.assertEqual(by_name["元素库"]["status"], "missing")
        self.assertIn("元素库", " ".join(out["next_actions"]))
        self.assertGreaterEqual(out["summary"]["supported"], 3)
        self.assertGreaterEqual(out["summary"]["missing"], 1)
        self.assertEqual(out["summary"]["total"], len(out["rows"]))

    def test_empty_project(self):
        p = Project.objects.create(name="空", key="EMP", owner=self.user)
        out = audit(p, include_env=False)
        self.assertFalse(out["has_knowledge"])
        self.assertIn("项目知识库", out["next_actions"][0])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_api(self):
        r = Client().get(f"/api/projects/{self.project.id}/capability-audit")
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        self.assertTrue(body["has_knowledge"])
        areas = {row["area"] for row in body["rows"]}
        self.assertIn("知识资产", areas)
        self.assertIn("执行能力", areas)
