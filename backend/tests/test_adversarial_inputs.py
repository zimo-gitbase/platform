"""对抗性输入：畸形参数必须 4xx，不能 500。"""
import json
from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model
from apps.projects.models import Project
from apps.projects.models import DiscoveredApi


class BadInputTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("adv", password="x")
        self.project = Project.objects.create(name="对抗", key="ADV", owner=self.user)
        self.api = DiscoveredApi.objects.create(project=self.project, method="GET", path="/x",
                                                source="manual")

    def post(self, url, body):
        return Client().post(url, data=json.dumps(body), content_type="application/json")

    def owner_client(self):
        c = Client(); c.force_login(self.user); return c

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_members_delete_non_numeric_user_id(self):
        r = self.owner_client().delete(f"/api/projects/{self.project.id}/members",
                                       data=json.dumps({"user_id": "abc"}),
                                       content_type="application/json")
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_reproduction_bad_defect_id(self):
        r = self.post(f"/api/projects/{self.project.id}/reproductions",
                      {"name": "x", "defect_id": "abc", "steps": [{"method": "GET", "path": "/x"}]})
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_exploratory_bad_api_and_max(self):
        r = self.post(f"/api/projects/{self.project.id}/exploratory/plan", {"api_id": "abc"})
        self.assertEqual(r.status_code, 400, r.content)
        r = self.post(f"/api/projects/{self.project.id}/exploratory/plan",
                      {"api_id": self.api.id, "max_cases": "abc"})
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_scenarios_bad_limit(self):
        r = self.post(f"/api/projects/{self.project.id}/scenarios/generate", {"limit": "abc"})
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_maintenance_bad_days_and_keep(self):
        r = Client().post("/api/maintenance", data='{"action":"prune","days":"abc"}',
                          content_type="application/json")
        self.assertEqual(r.status_code, 400, r.content)
        r = Client().post("/api/maintenance", data='{"action":"backup","keep":"abc"}',
                          content_type="application/json")
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_device_bad_platform(self):
        r = self.post(f"/api/projects/{self.project.id}/devices",
                      {"name": "d", "appium_url": "http://127.0.0.1:4723", "platform": "foo"})
        self.assertEqual(r.status_code, 400, r.content)
