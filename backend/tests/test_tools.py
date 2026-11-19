from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model
from apps.projects.models import Project
from apps.core.tools import call_tool
from apps.core.models import AuditLog


class ToolLayerTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("tl", password="x")
        self.project = Project.objects.create(name="工具项目", key="TOOL", owner=self.user)

    def test_unknown_tool_rejected(self):
        with self.assertRaises(ValueError):
            call_tool(self.project, "drop_database", {})

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_tool_endpoint_audited(self):
        client = Client()
        r = client.post(f"/api/projects/{self.project.id}/assistant/tool",
                        data='{"tool":"risk_ranking","args":{"limit":5}}',
                        content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["tool"], "risk_ranking")
        self.assertTrue(AuditLog.objects.filter(action="assistant.tool").exists())

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_bad_tool_400(self):
        client = Client()
        r = client.post(f"/api/projects/{self.project.id}/assistant/tool",
                        data='{"tool":"nope"}', content_type="application/json")
        self.assertEqual(r.status_code, 400)
