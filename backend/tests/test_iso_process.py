"""ISO 29119 过程级：测试计划与过程审计。"""
from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project, ProjectKnowledge
from apps.projects.standards import build_test_plan, process_audit


class IsoProcessTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("iso", password="x")
        self.project = Project.objects.create(name="ISO 项目", key="ISO9", owner=self.user)
        ProjectKnowledge.objects.create(project=self.project, status="ready", sections={
            "requirements": [{"code": "REQ-1", "title": "登录"}],
            "apis": [{"method": "POST", "path": "/login"}],
            "data_model": [{"name": "users", "columns": [{"name": "id", "type": "int"}]}],
            "stack_profile": {"platforms": ["web", "api"], "capabilities": {}},
            "capability_matrix": {"supported": [], "gaps": []},
        })

    def test_plan_has_levels_and_criteria(self):
        plan = build_test_plan(self.project)
        self.assertEqual(len(plan["levels"]), 4)
        self.assertIn("系统测试", [l["level"] for l in plan["levels"]])
        self.assertTrue(plan["entry_criteria"])
        self.assertTrue(plan["exit_criteria"])
        self.assertIn("测试计划", plan["markdown"])
        self.assertIn("入口准则", plan["markdown"])

    def test_process_audit_rows(self):
        out = process_audit(self.project)
        self.assertEqual(out["summary"]["total"], 11)
        self.assertGreaterEqual(out["summary"]["supported"], 3)
        missing = [r for r in out["rows"] if r["status"] == "missing"]
        self.assertTrue(any("评审" in r["item"] or "测试计划" in r["item"] for r in missing))

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_endpoints(self):
        c = Client()
        r = c.get(f"/api/projects/{self.project.id}/test-plan")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn("markdown", r.json())
        r = c.get(f"/api/projects/{self.project.id}/process-audit")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["summary"]["total"], 11)
