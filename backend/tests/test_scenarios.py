"""流程级高阶场景生成。"""
import json

from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project, BusinessFlow
from apps.testcases.models import TestCase


FLOW = {
    "name": "用户注册 → 登录", "entity": "users",
    "states": ["未注册", "已注册", "已登录"],
    "transitions": [{"from": "未注册", "to": "已注册", "action": "提交注册", "api": "POST /api/register"},
                    {"from": "已注册", "to": "已登录", "action": "登录", "api": "POST /api/login"}],
    "apis": ["POST /api/register", "POST /api/login", "GET /api/users/{id}"],
    "risks": ["重复注册", "登录态串号"], "source": "rule",
}


class ScenarioTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("sc", password="x")
        self.project = Project.objects.create(name="场景项目", key="SCN", owner=self.user)
        BusinessFlow.objects.create(project=self.project, source="rule", flows=[FLOW])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_generate_creates_multistep_case_and_dedupes(self):
        c = Client()
        r = c.post(f"/api/projects/{self.project.id}/scenarios/generate",
                   data=json.dumps({"limit": 5}), content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        body = r.json()
        self.assertEqual(len(body["created"]), 1)
        rec = body["created"][0]
        self.assertGreaterEqual(rec["steps"], 4)
        self.assertGreaterEqual(rec["chain"], 2)
        case = TestCase.objects.get(id=rec["id"])
        v = case.versions.get(version_no=1)
        self.assertIn("scenario", case.tags)
        self.assertEqual(v.test_data["request_chain"][0]["method"], "POST")
        self.assertTrue(any("校验最终状态" in (s.get("action") or "") for s in v.steps))
        r2 = c.post(f"/api/projects/{self.project.id}/scenarios/generate",
                    data="{}", content_type="application/json")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["created"], [])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_list_scenarios(self):
        Client().post(f"/api/projects/{self.project.id}/scenarios/generate",
                      data="{}", content_type="application/json")
        r = Client().get(f"/api/projects/{self.project.id}/scenarios/generate")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["cases"]), 1)
